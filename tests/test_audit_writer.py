"""Audit writer: outbox in the caller's transaction, ordered at-least-once delivery."""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import random
import sqlite3
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from papaia_kit.audit import AuditEventError
from papaia_kit.audit.outbox import MAX_BATCH, OutboxError, outbox_ddl
from papaia_kit.audit.writer import AsyncAuditWriter, AuditWriter, Backoff
from tests.audit_ingest import (
    AsyncFakeIngest,
    AsyncSqliteConnection,
    FakeIngest,
    async_sqlite_connect,
    sqlite_connect,
)
from tests.conftest import REPO_ROOT

Event = dict[str, Any]


def _template() -> Event:
    vectors = json.loads((REPO_ROOT / "testing/vectors/audit.v1.json").read_text("utf-8"))
    row: Event = next(v["row"] for v in vectors["valid"] if v["stage"] == "submission")
    del row["source_seq"]
    return row


TEMPLATE = _template()


def event(**changes: Any) -> Event:
    row = copy.deepcopy(TEMPLATE)
    row.update(changes)
    return row


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "module.db"
    AuditWriter(sqlite_connect(path), FakeIngest()).ensure_schema()
    return path


@pytest.fixture
def ingest() -> FakeIngest:
    return FakeIngest()


def make_writer(db: Path, ingest: FakeIngest, **options: Any) -> AuditWriter:
    return AuditWriter(sqlite_connect(db), ingest, **options)


def write(writer: AuditWriter, db: Path, count: int) -> list[int]:
    """Write ``count`` events, each in its own committed caller transaction."""
    seqs = []
    with sqlite3.connect(db) as conn:
        for _ in range(count):
            seqs.append(writer.write(conn, event()))
            conn.commit()
    return seqs


def outbox_rows(db: Path) -> list[int]:
    with sqlite3.connect(db) as conn:
        return [r[0] for r in conn.execute("SELECT source_seq FROM audit_outbox ORDER BY 1")]


# --- writing into the outbox ------------------------------------------------


def test_write_assigns_gapless_source_seq_from_one(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    assert write(writer, db, 3) == [1, 2, 3]
    assert outbox_rows(db) == [1, 2, 3]


def test_write_is_part_of_the_callers_transaction(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE effect (id INTEGER)")
        conn.commit()
        conn.execute("INSERT INTO effect VALUES (1)")
        assert writer.write(conn, event()) == 1
        conn.rollback()
    assert outbox_rows(db) == []
    # The rolled back number is reused: the counter stays gapless.
    assert write(writer, db, 1) == [1]


def test_write_stores_the_event_with_its_source_seq(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    write(writer, db, 1)
    with sqlite3.connect(db) as conn:
        (body,) = conn.execute("SELECT body FROM audit_outbox").fetchone()
    assert json.loads(body) == {**TEMPLATE, "source_seq": 1}


def test_write_rejects_an_invalid_event_and_stores_nothing(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    with sqlite3.connect(db) as conn, pytest.raises(AuditEventError) as raised:
        writer.write(conn, event(payload="secret document text"))
    assert "secret document text" not in str(raised.value)
    assert outbox_rows(db) == []


@pytest.mark.parametrize(
    "bad", [{"source_seq": 7}, {"source": "papaia-flow"}, {"seq": 1}, {"hash": "x"}]
)
def test_write_refuses_fields_the_writer_or_store_assigns(
    db: Path, ingest: FakeIngest, bad: Event
) -> None:
    writer = make_writer(db, ingest)
    with sqlite3.connect(db) as conn, pytest.raises(AuditEventError):
        writer.write(conn, event(**bad))
    assert outbox_rows(db) == []


def test_write_without_outbox_tables_fails(tmp_path: Path, ingest: FakeIngest) -> None:
    path = tmp_path / "empty.db"
    writer = make_writer(path, ingest)
    with sqlite3.connect(path) as conn, pytest.raises(OutboxError):
        writer.write(conn, event())


class _UndefinedTableError(Exception):
    """Shape of the undefined-table error of psycopg 3 (``sqlstate``) and psycopg2 (``pgcode``)."""

    def __init__(self, attribute: str) -> None:
        super().__init__('relation "audit_outbox_state" does not exist')
        setattr(self, attribute, "42P01")


class _MissingTableConnection:
    """DB-API connection of a PostgreSQL database without the outbox tables."""

    def __init__(self, attribute: str) -> None:
        self.attribute = attribute
        # PEP 249 method; this fake serves as its own result.
        self.cursor: Callable[[], _MissingTableConnection] = lambda: self

    def execute(self, statement: str, params: object = None) -> None:
        raise _UndefinedTableError(self.attribute)

    def close(self) -> None:
        return


@pytest.mark.parametrize("attribute", ["sqlstate", "pgcode"])
def test_write_without_postgres_outbox_tables_fails(ingest: FakeIngest, attribute: str) -> None:
    writer = AuditWriter(sqlite_connect(Path("unused.db")), ingest, dialect="postgres")
    with pytest.raises(OutboxError):
        writer.write(_MissingTableConnection(attribute), event())


def test_ensure_schema_is_idempotent_and_keeps_the_counter(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    write(writer, db, 2)
    writer.ensure_schema()
    assert write(writer, db, 1) == [3]


def test_outbox_ddl_covers_both_dialects() -> None:
    for dialect in ("sqlite", "postgres"):
        ddl = " ".join(outbox_ddl(dialect))
        assert "audit_outbox" in ddl
        assert "audit_outbox_state" in ddl
    assert "bigint" in " ".join(outbox_ddl("postgres"))
    with pytest.raises(ValueError, match="dialect"):
        outbox_ddl("mysql")  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "options",
    [
        {"batch_size": 0},
        {"batch_size": MAX_BATCH + 1},
        {"idle_interval": 0},
        {"dialect": "oracle"},
    ],
)
def test_writer_options_are_checked(db: Path, ingest: FakeIngest, options: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        make_writer(db, ingest, **options)


# --- delivery ----------------------------------------------------------------


def test_delivery_keeps_order_and_purges_after_ack(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    write(writer, db, 5)
    result = writer.deliver_once()
    assert result.ok
    assert (result.sent, result.acknowledged) == (5, 5)
    assert ingest.order == [1, 2, 3, 4, 5]
    assert outbox_rows(db) == []


def test_delivery_sends_at_most_one_batch_in_order(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest, batch_size=2)
    write(writer, db, 5)
    while outbox_rows(db):
        assert writer.deliver_once().ok
    assert ingest.calls == [[1, 2], [3, 4], [5]]
    assert ingest.order == [1, 2, 3, 4, 5]


def test_default_batch_is_the_ingest_limit(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    write(writer, db, MAX_BATCH + 1)
    writer.deliver_once()
    writer.deliver_once()
    assert [len(call) for call in ingest.calls] == [MAX_BATCH, 1]


def test_empty_outbox_sends_nothing(db: Path, ingest: FakeIngest) -> None:
    result = make_writer(db, ingest).deliver_once()
    assert result.ok
    assert result.sent == 0
    assert ingest.calls == []


def test_failed_delivery_keeps_rows_and_retry_keeps_order(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest, batch_size=2)
    write(writer, db, 3)
    ingest.fail = 1
    result = writer.deliver_once()
    assert not result.ok
    assert result.error == "unreachable"
    assert outbox_rows(db) == [1, 2, 3]
    write(writer, db, 1)
    while outbox_rows(db):
        assert writer.deliver_once().ok
    assert ingest.order == [1, 2, 3, 4]


def test_lost_ack_is_resent_and_stored_once(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    write(writer, db, 3)
    ingest.lose_ack = 1
    assert not writer.deliver_once().ok
    assert outbox_rows(db) == [1, 2, 3]
    assert writer.deliver_once().ok
    # At least once on the wire, exactly once in the store (idempotency key source_seq).
    assert ingest.calls == [[1, 2, 3], [1, 2, 3]]
    assert ingest.order == [1, 2, 3]
    assert outbox_rows(db) == []


def test_no_row_is_lost_on_restart(db: Path, ingest: FakeIngest) -> None:
    first = make_writer(db, ingest)
    write(first, db, 3)
    ingest.lose_ack = 1
    first.deliver_once()
    del first
    restarted = make_writer(db, ingest)
    assert write(restarted, db, 1) == [4]
    while outbox_rows(db):
        assert restarted.deliver_once().ok
    assert ingest.order == [1, 2, 3, 4]
    assert sorted(ingest.stored) == [1, 2, 3, 4]


def test_partial_ack_purges_only_acknowledged_rows(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    write(writer, db, 3)
    ingest.ack_limit = 2
    result = writer.deliver_once()
    assert (result.sent, result.acknowledged) == (3, 2)
    assert outbox_rows(db) == [3]
    ingest.ack_limit = None
    writer.deliver_once()
    assert ingest.calls[-1] == [3]
    assert outbox_rows(db) == []


@pytest.mark.parametrize(
    "reply",
    [
        b"not json",
        b"[]",
        b'{"acknowledged": [], "extra": 1}',
        b'{"acknowledged": [{"source_seq": 1}]}',
        b'{"acknowledged": [{"source_seq": 1, "seq": 5, "x": 1}]}',
        b'{"acknowledged": [{"source_seq": 9, "seq": 5}]}',
        b'{"acknowledged": [{"source_seq": true, "seq": 5}]}',
        b'{"acknowledged": [{"source_seq": 1, "seq": 0}]}',
        b'{"acknowledged": [{"source_seq": 1, "seq": 5.0}]}',
        b'{"acknowledged": [{"source_seq": 1, "seq": 5}, {"source_seq": 1, "seq": 6}]}',
        b'{"acknowledged": []}',
        b'{"acknowledged": [{"source_seq": 1, "seq": NaN}]}',
        # Only a leading run of the batch, in order, with rising seq, is an
        # acknowledgement: anything else would let a later row overtake an
        # earlier one in papaia-audit.
        b'{"acknowledged": [{"source_seq": 2, "seq": 5}]}',
        b'{"acknowledged": [{"source_seq": 2, "seq": 6}, {"source_seq": 1, "seq": 5}]}',
        b'{"acknowledged": [{"source_seq": 1, "seq": 6}, {"source_seq": 2, "seq": 5}]}',
        b'{"acknowledged": [{"source_seq": 1, "seq": 5}, {"source_seq": 2, "seq": 5}]}',
    ],
)
def test_malformed_ack_purges_nothing(db: Path, ingest: FakeIngest, reply: bytes) -> None:
    writer = make_writer(db, ingest)
    write(writer, db, 2)
    ingest.reply = reply
    result = writer.deliver_once()
    assert not result.ok
    assert result.error in {"bad_ack", "not_acknowledged"}
    assert outbox_rows(db) == [1, 2]


def test_corrupt_outbox_row_stops_delivery(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    write(writer, db, 2)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE audit_outbox SET body = '{\"source_seq\": 9}' WHERE source_seq = 1")
    result = writer.deliver_once()
    assert result.error == "corrupt_row"
    assert ingest.calls == []
    assert outbox_rows(db) == [1, 2]


def test_failures_are_logged_without_content(
    db: Path, ingest: FakeIngest, caplog: pytest.LogCaptureFixture
) -> None:
    writer = make_writer(db, ingest)
    write(writer, db, 1)
    ingest.reply = b'{"acknowledged": "' + TEMPLATE["sub"].encode() + b'"}'
    with caplog.at_level(logging.DEBUG, logger="papaia_kit.audit"):
        writer.deliver_once()
    assert caplog.records
    assert TEMPLATE["sub"] not in caplog.text
    assert TEMPLATE["correlation_id"] not in caplog.text


def test_status_reports_depth_and_oldest_time(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(db, ingest)
    assert writer.status().depth == 0
    assert writer.status().oldest_time is None
    with sqlite3.connect(db) as conn:
        writer.write(conn, event(time="2026-11-20T09:14:05.000Z"))
        writer.write(conn, event(time="2026-11-20T09:14:03.120Z"))
        conn.commit()
    status = writer.status()
    assert status.depth == 2
    assert status.oldest_time == "2026-11-20T09:14:03.120Z"


# --- backoff and the delivery loop -------------------------------------------


def test_backoff_grows_exponentially_up_to_the_cap() -> None:
    backoff = Backoff(base=1.0, cap=30.0, rng=random.Random(7))  # noqa: S311 - jitter
    for attempt, ceiling in enumerate([1, 2, 4, 8, 16, 30, 30, 30]):
        delay = backoff.delay(attempt)
        assert ceiling / 2 <= delay <= ceiling
    with pytest.raises(ValueError):
        Backoff(base=0)
    with pytest.raises(ValueError):
        Backoff(base=2.0, cap=1.0)


def test_run_retries_until_delivered_and_stops(db: Path, ingest: FakeIngest) -> None:
    writer = make_writer(
        db, ingest, batch_size=2, idle_interval=0.01, backoff=Backoff(base=0.001, cap=0.002)
    )
    write(writer, db, 5)
    ingest.fail = 3
    stop = threading.Event()
    worker = threading.Thread(target=writer.run, args=(stop,))
    worker.start()
    try:
        for _ in range(500):
            if not outbox_rows(db):
                break
            stop.wait(0.01)
    finally:
        stop.set()
        worker.join(timeout=5)
    assert not worker.is_alive()
    assert ingest.order == [1, 2, 3, 4, 5]


# --- async variant -------------------------------------------------------------


def make_async_writer(db: Path, ingest: FakeIngest, **options: Any) -> AsyncAuditWriter:
    return AsyncAuditWriter(async_sqlite_connect(db), AsyncFakeIngest(ingest), **options)


async def async_write(writer: AsyncAuditWriter, db: Path, count: int) -> list[int]:
    seqs = []
    async with async_sqlite_connect(db)() as conn:
        for _ in range(count):
            seqs.append(await writer.write(conn, event()))
            await conn.commit()
    return seqs


def test_async_writer_writes_in_the_callers_transaction(db: Path, ingest: FakeIngest) -> None:
    writer = make_async_writer(db, ingest)

    async def scenario() -> list[int]:
        conn = AsyncSqliteConnection(sqlite3.connect(db))
        try:
            await writer.write(conn, event())
            await conn.rollback()
        finally:
            conn.raw.close()
        return await async_write(writer, db, 2)

    assert asyncio.run(scenario()) == [1, 2]


def test_async_writer_retries_and_keeps_order(db: Path, ingest: FakeIngest) -> None:
    writer = make_async_writer(db, ingest, batch_size=2)

    async def scenario() -> None:
        await async_write(writer, db, 3)
        ingest.fail = 1
        assert not (await writer.deliver_once()).ok
        ingest.lose_ack = 1
        assert not (await writer.deliver_once()).ok
        while outbox_rows(db):
            assert (await writer.deliver_once()).ok
        status = await writer.status()
        assert status.depth == 0

    asyncio.run(scenario())
    assert ingest.order == [1, 2, 3]
    assert ingest.calls == [[1, 2], [1, 2], [3]]


def test_async_ensure_schema_creates_the_outbox(tmp_path: Path, ingest: FakeIngest) -> None:
    path = tmp_path / "fresh.db"
    writer = make_async_writer(path, ingest)

    async def scenario() -> list[int]:
        await writer.ensure_schema()
        await writer.ensure_schema()
        return await async_write(writer, path, 2)

    assert asyncio.run(scenario()) == [1, 2]


def test_async_run_delivers_and_stops(db: Path, ingest: FakeIngest) -> None:
    writer = make_async_writer(
        db, ingest, idle_interval=0.01, backoff=Backoff(base=0.001, cap=0.002)
    )

    async def scenario() -> None:
        await async_write(writer, db, 3)
        ingest.fail = 2
        stop = asyncio.Event()
        task = asyncio.create_task(writer.run(stop))
        for _ in range(500):
            if not outbox_rows(db):
                break
            await asyncio.sleep(0.01)
        stop.set()
        await asyncio.wait_for(task, timeout=5)

    asyncio.run(scenario())
    assert ingest.order == [1, 2, 3]
