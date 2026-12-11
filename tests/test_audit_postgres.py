"""The outbox and its quarantine on a real PostgreSQL, sync (psycopg) and async.

Runs only when ``PAPAIA_KIT_TEST_POSTGRES_DSN`` names a database whose user may
create schemas and roles, and psycopg 3 is installed; skipped otherwise. Locally::

    docker run --rm -d -p 55432:5432 -e POSTGRES_PASSWORD=kit postgres:17
    PAPAIA_KIT_TEST_POSTGRES_DSN=postgresql://postgres:kit@127.0.0.1:55432/postgres \\
        uv run --with "psycopg[binary]==3.2.10" python -m pytest tests/test_audit_postgres.py

Each test works in a schema of its own, dropped afterwards.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from typing import Any

import pytest

from papaia_kit.audit.outbox import encode_row
from papaia_kit.audit.writer import AsyncAuditWriter, AuditWriter, QuarantinePolicy
from tests.audit_ingest import INVALID, AsyncFakeIngest, FakeIngest
from tests.test_audit_writer import event

DSN = os.environ.get("PAPAIA_KIT_TEST_POSTGRES_DSN", "")
if not DSN:
    pytest.skip("PAPAIA_KIT_TEST_POSTGRES_DSN is not set", allow_module_level=True)
psycopg: Any = pytest.importorskip("psycopg")

SOURCE = "papaia-flow"
NOW = 1_796_893_200.0  # 2026-12-10T09:00:00Z


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


class Database:
    """A schema of its own and, on demand, a role with the outbox's privileges only."""

    def __init__(self, admin: Any) -> None:
        self.admin = admin
        self.schema = f"kit_{uuid.uuid4().hex[:12]}"
        self.role: str | None = None
        admin.execute(f'CREATE SCHEMA "{self.schema}"')

    def options(self) -> str:
        return f"-c search_path={self.schema}"

    @contextmanager
    def sync(self) -> Iterator[Any]:
        with psycopg.connect(DSN, options=self.options()) as conn:
            if self.role:
                conn.execute(f'SET ROLE "{self.role}"')
                conn.commit()
            yield conn

    @asynccontextmanager
    async def asynchronous(self) -> AsyncIterator[Any]:
        conn = await psycopg.AsyncConnection.connect(DSN, options=self.options())
        try:
            yield conn
        finally:
            await conn.close()

    def run(self, sql: str, params: tuple[Any, ...] = ()) -> list[Any]:
        """One statement as the owner of the schema, whatever role the writer has."""
        with psycopg.connect(DSN, options=self.options()) as conn:
            cur = conn.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
            conn.commit()
            return list(rows)

    def limited_role(self) -> str:
        """A role with the privileges of contract/audit.md on the outbox, none on the quarantine."""
        self.role = f"kit_role_{uuid.uuid4().hex[:12]}"
        role, schema = self.role, self.schema
        for statement in (
            f'CREATE ROLE "{role}" NOLOGIN',
            f'GRANT "{role}" TO CURRENT_USER',
            f'GRANT USAGE ON SCHEMA "{schema}" TO "{role}"',
            f'GRANT SELECT, UPDATE ON "{schema}".audit_outbox_state TO "{role}"',
            f'GRANT SELECT, INSERT, DELETE ON "{schema}".audit_outbox TO "{role}"',
        ):
            self.admin.execute(statement)
        return role

    def drop(self) -> None:
        self.admin.execute(f'DROP SCHEMA "{self.schema}" CASCADE')
        if self.role:
            self.admin.execute(f'DROP ROLE "{self.role}"')


@pytest.fixture
def database() -> Iterator[Database]:
    with psycopg.connect(DSN, autocommit=True) as admin:
        db = Database(admin)
        try:
            yield db
        finally:
            db.drop()


@pytest.fixture
def clock() -> Clock:
    return Clock()


def make_writer(database: Database, ingest: Any, clock: Clock, **limits: Any) -> AuditWriter:
    return AuditWriter(
        database.sync,
        ingest,
        dialect="postgres",
        source=SOURCE,
        quarantine=QuarantinePolicy(clock=clock, **limits),
    )


def write(writer: AuditWriter, database: Database, count: int) -> list[int]:
    seqs = []
    with database.sync() as conn:
        for _ in range(count):
            seqs.append(writer.write(conn, event()))
            conn.commit()
    return seqs


def spoil(database: Database, source_seq: int) -> str:
    """The stored row becomes one papaia-audit refuses (an operation without sub)."""
    ((body,),) = database.run("SELECT body FROM audit_outbox WHERE source_seq = %s", (source_seq,))
    row = json.loads(body)
    row["sub"] = None
    row["detail"] = {"note": "Grüße"}  # bytes, not characters, count for the cap
    spoiled = encode_row(row)
    database.run("UPDATE audit_outbox SET body = %s WHERE source_seq = %s", (spoiled, source_seq))
    return spoiled


def outbox_rows(database: Database) -> list[int]:
    return [r[0] for r in database.run("SELECT source_seq FROM audit_outbox ORDER BY 1")]


def drain(writer: AuditWriter) -> list[Any]:
    results = []
    for _ in range(50):
        result = writer.deliver_once()
        results.append(result)
        if not result.ok or result.sent == 0:
            break
    return results


def test_schema_is_idempotent_and_has_the_documented_types(database: Database) -> None:
    writer = make_writer(database, FakeIngest(), Clock())
    writer.ensure_schema()
    writer.ensure_schema()
    columns = database.run(
        "SELECT table_name, column_name, data_type FROM information_schema.columns"
        " WHERE table_schema = %s AND table_name LIKE 'audit_outbox%%'"
        " ORDER BY table_name, ordinal_position",
        (database.schema,),
    )
    assert ("audit_outbox_quarantine", "source_seq", "bigint") in columns
    assert ("audit_outbox_breaker", "made_at", "text") in columns


def test_quarantine_archive_breaker_and_resume(database: Database, clock: Clock) -> None:
    ingest = FakeIngest()
    writer = make_writer(database, ingest, clock, max_per_hour=2)
    writer.ensure_schema()
    write(writer, database, 7)
    spoiled = spoil(database, 2)
    for seq in (4, 6):
        spoil(database, seq)

    archived: list[Any] = []
    results = []
    for _ in range(6):  # an archive by cron after every delivery
        results.append(writer.deliver_once())
        writer.archive_quarantine(archived.extend)
        clock.now += 60
    assert [r.quarantined for r in results] == [0, 1, 0, 1, 0, 0]
    assert results[-1].error == "quarantine_limit"  # the archive did not reset the breaker
    assert [e.source_seq for e in archived] == [2, 4]
    assert archived[0].line == spoiled
    assert outbox_rows(database) == [6, 7]

    status = writer.status()
    assert (status.depth, status.quarantined, status.quarantine_waiting) == (2, 0, 0)

    assert writer.resume_breaker("host:ops") == 8
    assert writer.unbacked_resumes() == []
    assert all(r.ok for r in drain(writer))
    assert ingest.order == list(range(1, 9))
    assert ingest.stored[8]["operation"] == "audit_quarantine.resume"
    assert writer.unbacked_resumes() == []
    assert writer.archive_quarantine(archived.extend) == 1


def test_marker_refused_takes_the_entry_back(database: Database, clock: Clock) -> None:
    ingest = FakeIngest()
    writer = make_writer(database, ingest, clock, max_per_hour=1)
    writer.ensure_schema()
    write(writer, database, 2)
    spoil(database, 1)
    ingest.refuse_markers = INVALID
    for _ in range(3):
        assert writer.deliver_once().error == "rejected"
    assert database.run("SELECT COUNT(*) FROM audit_outbox_quarantine") == [(0,)]
    assert database.run("SELECT COUNT(*) FROM audit_outbox_breaker") == [(0,)]
    ingest.refuse_markers = None
    assert writer.deliver_once().quarantined == 1  # taken-back entries did not count


def test_cap_counts_bytes(database: Database, clock: Clock) -> None:
    ingest = FakeIngest()
    probe = make_writer(database, ingest, clock)
    probe.ensure_schema()
    write(probe, database, 2)
    spoil(database, 1)
    assert probe.deliver_once().quarantined == 1
    ((used,),) = database.run(
        "SELECT SUM(octet_length(line) + octet_length(marker)) FROM audit_outbox_quarantine"
    )
    ((line, marker),) = database.run("SELECT line, marker FROM audit_outbox_quarantine")
    assert used == len(line.encode()) + len(marker.encode()) > len(line) + len(marker)
    write(probe, database, 1)
    spoil(database, 3)
    full = make_writer(database, ingest, clock, max_bytes=2 * used - 1)
    assert full.deliver_once().acknowledged == 1
    assert full.deliver_once().error == "quarantine_full"
    assert make_writer(database, ingest, clock, max_bytes=2 * used).deliver_once().quarantined


def test_missing_privileges_hold_only_the_refused_row(
    database: Database, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    ingest = FakeIngest()
    make_writer(database, ingest, clock).ensure_schema()
    role = database.limited_role()
    writer = make_writer(database, ingest, clock)
    write(writer, database, 3)
    spoil(database, 2)
    with caplog.at_level(logging.WARNING, logger="papaia_kit.audit"):
        results = drain(writer)
    assert [(r.acknowledged, r.error) for r in results] == [
        (1, None),
        (0, "quarantine_unavailable"),
    ]
    assert "audit_outbox_quarantine is not granted" in caplog.text
    # The privileges contract/audit.md names are enough.
    database.admin.execute(
        f'GRANT SELECT, INSERT, DELETE ON "{database.schema}".audit_outbox_quarantine,'
        f' "{database.schema}".audit_outbox_breaker TO "{role}"'
    )
    writer = make_writer(database, ingest, clock)
    assert all(r.ok for r in drain(writer))
    assert ingest.order == [1, 2, 3]
    assert writer.status().quarantined == 1
    # Without SELECT the status still answers (for the metric and doctor), with no
    # quarantine, also for a writer without source.
    database.admin.execute(
        f'REVOKE SELECT ON "{database.schema}".audit_outbox_quarantine FROM "{role}"'  # noqa: S608
    )
    write(writer, database, 1)
    plain = AuditWriter(database.sync, ingest, dialect="postgres")
    assert plain.status().depth == writer.status().depth == 1
    assert plain.status().quarantined == writer.status().quarantined == 0
    assert writer.quarantine_entries() == []
    database.admin.execute(
        f'GRANT SELECT ON "{database.schema}".audit_outbox_quarantine TO "{role}"'
    )
    assert writer.resume_breaker("host:ops") == 5
    assert writer.archive_quarantine(lambda found: None) == 1


def test_missing_table_holds_only_the_refused_row(database: Database, clock: Clock) -> None:
    ingest = FakeIngest()
    writer = make_writer(database, ingest, clock)
    writer.ensure_schema()
    write(writer, database, 3)
    spoil(database, 2)
    database.run("DROP TABLE audit_outbox_breaker")
    results = drain(writer)
    assert [(r.acknowledged, r.error) for r in results] == [
        (1, None),
        (0, "quarantine_unavailable"),
    ]
    assert database.run("SELECT COUNT(*) FROM audit_outbox_quarantine") == [(0,)]
    database.run("DROP TABLE audit_outbox_quarantine")
    assert writer.status().quarantined == 0
    assert writer.quarantine_entries() == []
    assert writer.deliver_once().error == "quarantine_unavailable"
    assert outbox_rows(database) == [2, 3]


def test_async_writer_on_postgres(database: Database, clock: Clock) -> None:
    ingest = FakeIngest()
    make_writer(database, ingest, clock).ensure_schema()
    writer = AsyncAuditWriter(
        database.asynchronous,
        AsyncFakeIngest(ingest),
        dialect="postgres",
        source=SOURCE,
        quarantine=QuarantinePolicy(clock=clock, max_per_hour=1),
    )

    async def scenario() -> None:
        async with database.asynchronous() as conn:
            for _ in range(3):
                await writer.write(conn, event())
                await conn.commit()
        spoil(database, 1)
        spoil(database, 2)
        assert (await writer.deliver_once()).quarantined == 1
        assert (await writer.deliver_once()).error == "quarantine_limit"
        archived: list[Any] = []
        assert await writer.archive_quarantine(archived.extend) == 1
        assert (await writer.deliver_once()).error == "quarantine_limit"
        assert await writer.resume_breaker("host:ops") == 4
        assert (await writer.deliver_once()).quarantined == 1
        assert (await writer.deliver_once()).acknowledged == 2
        assert await writer.unbacked_resumes() == []
        status = await writer.status()
        assert (status.depth, status.quarantined) == (0, 1)

    asyncio.run(scenario())
    assert ingest.order == [1, 2, 3, 4]
