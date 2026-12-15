"""Quarantine of rows papaia-audit refuses for good, and the marker row that replaces them."""

from __future__ import annotations

import asyncio
import hashlib
import importlib
import json
import logging
import os
import sqlite3
import subprocess
import sys
import threading
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager, closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from papaia_kit.audit import validate_event
from papaia_kit.audit.outbox import (
    QUARANTINE_CODE,
    OutboxError,
    OutboxStatus,
    QuarantineEntry,
    delivery_writer,
    encode_row,
    ingest_error_code,
    outbox_ddl,
    quarantine_marker,
    refusal_action,
    resume_backed,
    resume_row,
)
from papaia_kit.audit.transport import IngestError
from papaia_kit.audit.writer import (
    AsyncAuditWriter,
    AuditWriter,
    FileAuditWriter,
    QuarantinePolicy,
)
from tests.audit_ingest import (
    GAP,
    INVALID,
    UNSUPPORTED,
    AsyncFakeIngest,
    AsyncSqliteConnection,
    AsyncSqliteResult,
    FakeIngest,
    async_sqlite_connect,
    sqlite_connect,
)
from tests.conftest import REPO_ROOT
from tests.test_audit_writer import TEMPLATE, event, outbox_rows, write

SOURCE = "papaia-flow"
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC).timestamp()


class Clock:
    """A settable clock for the breaker's hour."""

    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> float:
        return self.now


class Crash(BaseException):
    """Stands for the process dying at this point: nothing after it runs."""


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "module.db"
    AuditWriter(sqlite_connect(path), FakeIngest()).ensure_schema()
    return path


@pytest.fixture
def ingest() -> FakeIngest:
    return FakeIngest()


def policy(clock: Clock, **limits: Any) -> QuarantinePolicy:
    return QuarantinePolicy(clock=clock, **limits)


def make_writer(db: Path, ingest: Any, clock: Clock, **limits: Any) -> AuditWriter:
    return AuditWriter(
        sqlite_connect(db), ingest, source=SOURCE, quarantine=policy(clock, **limits)
    )


def spoil(db: Path, source_seq: int) -> str:
    """Make the stored row one papaia-audit refuses as invalid (an operation without sub)."""
    with closing(sqlite3.connect(db)) as conn:
        (body,) = conn.execute(
            "SELECT body FROM audit_outbox WHERE source_seq = ?", (source_seq,)
        ).fetchone()
        row = json.loads(body)
        row["sub"] = None
        spoiled = encode_row(row)
        conn.execute("UPDATE audit_outbox SET body = ? WHERE source_seq = ?", (spoiled, source_seq))
        conn.commit()
    return spoiled


def entries(db: Path) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(
            "SELECT source_seq, reason, sha256, line, marker FROM audit_outbox_quarantine"
            " ORDER BY source_seq"
        ).fetchall()


def drain(writer: AuditWriter, limit: int = 50) -> list[Any]:
    """Call deliver_once until the outbox is empty or a call fails; return the results."""
    results = []
    for _ in range(limit):
        result = writer.deliver_once()
        results.append(result)
        if not result.ok or result.sent == 0:
            break
    return results


def assert_gapless(ingest: FakeIngest, count: int) -> None:
    """What ``papaia-ctl audit verify`` checks per source: 1..count stored in order, seq rising."""
    assert ingest.order == list(range(1, count + 1))
    seqs = [ingest.stored[n]["seq"] for n in ingest.order]
    assert seqs == sorted(seqs)
    assert len(set(seqs)) == count


# --- the decision ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "code", "action"),
    [
        (422, "audit.invalid_submission", "quarantine"),
        (422, "audit.unsupported_format", "hold"),
        (422, "audit.source_seq_gap", "hold"),
        (422, "audit.something_new", "hold"),
        (422, None, "hold"),
        (400, "audit.invalid_submission", "hold"),
        (401, None, "hold"),
        (403, "audit.invalid_submission", "hold"),
        (409, None, "hold"),
        (413, None, "hold"),
        (429, None, "hold"),
        (500, "audit.invalid_submission", "hold"),
        (502, None, "hold"),
        (503, None, "hold"),
        (None, None, "hold"),
        (None, "audit.invalid_submission", "hold"),
    ],
)
def test_only_a_definite_refusal_of_the_row_quarantines(
    status: int | None, code: str | None, action: str
) -> None:
    assert refusal_action(status, code) == action


@pytest.mark.parametrize(
    ("payload", "code"),
    [
        (b'{"error_code": "audit.invalid_submission"}', "audit.invalid_submission"),
        (b'{"error_code": "audit.unsupported_format", "x": 1}', "audit.unsupported_format"),
        (b'{"error_code": "PK-INPUT-001"}', None),
        (b'{"error_code": "audit.Invalid"}', None),
        (b'{"error_code": "audit.invalid_submission\\n"}', None),
        (b'{"code": "audit.invalid_submission"}', None),
        (b'["audit.invalid_submission"]', None),
        (b'{"error_code": NaN}', None),
        (b"not json", None),
        (b"\xff\xfe", None),
        (b"[" * 5000 + b"]" * 5000, None),
        (b'{"error_code": "audit.invalid_submission", "pad": "' + b"x" * 70000 + b'"}', None),
    ],
)
def test_reason_code_of_a_refusal(payload: bytes, code: str | None) -> None:
    assert ingest_error_code(payload) == code


# --- the marker ------------------------------------------------------------------

# The core's deliveries (model gateway, papaia-ctl) send this row, field for field and in
# this order; the kit's marker must stay identical to it.
CORE_FIELDS = [
    "format",
    "time",
    "source_seq",
    "correlation_id",
    "writer",
    "role",
    "sub",
    "identity_kind",
    "service_account",
    "azp",
    "aud",
    "catalog_id",
    "operation",
    "effect",
    "object_ref",
    "data_class",
    "result",
    "error_code",
    "detail",
    "event",
]


def test_marker_is_the_row_the_core_sends() -> None:
    line = encode_row({**event(), "source_seq": 7}).encode("utf-8")
    marker = quarantine_marker(
        "papaia-flow",
        "papaia-flow/audit-delivery",
        7,
        line,
        QUARANTINE_CODE,
        time="2026-12-10T09:00:00.120Z",
    )
    assert list(marker) == CORE_FIELDS
    assert marker == {
        "format": "papaia.audit/1",
        "time": "2026-12-10T09:00:00.120Z",
        "source_seq": 7,
        "correlation_id": TEMPLATE["correlation_id"],
        "writer": "papaia-flow/audit-delivery",
        "role": "server",
        "sub": "papaia-flow",
        "identity_kind": "service",
        "service_account": "papaia-flow",
        "azp": "papaia-flow",
        "aud": None,
        "catalog_id": "papaia-flow.audit_outbox",
        "operation": "audit_outbox.quarantine",
        "effect": "write",
        "object_ref": {"type": "audit_row", "id": "7"},
        "data_class": None,
        "result": "error",
        "error_code": "audit.invalid_submission",
        "detail": {
            "statement_hash": "sha256:" + hashlib.sha256(line).hexdigest(),
            "bytes": len(line),
        },
        "event": "operation",
    }
    validate_event(marker, stage="submission")


def test_marker_equals_the_shared_vector() -> None:
    """The vector ``outbox_quarantine_marker`` is the output of the core's own marker
    function (``tools/lib/audit_outbox.py``, ``marker()``) for this refused row, time
    fixed. The core is no dependency of the kit, so the kit's tests compare against the
    vector, and the next test against the core's code when it is at hand."""
    vectors = json.loads((REPO_ROOT / "testing/vectors/audit.v1.json").read_text("utf-8"))
    (vector,) = [v for v in vectors["valid"] if v["name"] == "outbox_quarantine_marker"]
    refused = {
        "format": "papaia.audit/1",
        "time": "2026-11-21T11:05:00.000Z",
        "source_seq": 4711,
        "correlation_id": "0193a7c1-2b3d-7e4f-9a1b-2c3d4e5f6b06",
        "writer": "papaia-flow/flow-worker",
        "result": "allowed",
        "event": "operation",
    }
    marker = quarantine_marker(
        "papaia-flow",
        delivery_writer("papaia-flow"),
        4711,
        encode_row(refused).encode("utf-8"),
        "audit.invalid_submission",
        time=vector["row"]["time"],
    )
    assert marker == vector["row"]


def test_marker_equals_the_cores_code_when_at_hand(monkeypatch: pytest.MonkeyPatch) -> None:
    """``PAPAIA_CORE_TOOLS`` names the ``tools`` folder of a papaia core checkout."""
    tools = os.environ.get("PAPAIA_CORE_TOOLS", "")
    if not tools:
        pytest.skip("PAPAIA_CORE_TOOLS is not set")
    monkeypatch.syspath_prepend(tools)
    core = importlib.import_module("lib.audit_outbox")
    stamp = "2026-12-10T09:00:00.120Z"
    monkeypatch.setattr(core, "_now", lambda: stamp)
    line = encode_row({**event(), "source_seq": 7}).encode("utf-8")
    for source in ("papaia-flow", "papaia-ctl"):
        ours = quarantine_marker(
            source, delivery_writer(source), 7, line, QUARANTINE_CODE, time=stamp
        )
        theirs = core.marker(source, delivery_writer(source), 7, line, QUARANTINE_CODE)
        assert json.dumps(ours) == json.dumps(theirs)


@pytest.mark.parametrize(
    "line",
    [
        b'{"correlation_id": "AKIAABCDEFGHIJKLMNOP"}',
        b'{"correlation_id": "' + b"a" * 65 + b'"}',
        b'{"correlation_id": "has space"}',
        b'{"correlation_id": 7}',
        b"[1, 2]",
        b"not json at all",
        b"\xff\xfe\x00",
        b"",
    ],
)
def test_marker_replaces_an_unusable_correlation_id(line: bytes) -> None:
    marker = quarantine_marker(SOURCE, delivery_writer(SOURCE), 3, line, QUARANTINE_CODE)
    validate_event(marker, stage="submission")
    assert marker["correlation_id"].count("-") == 4  # a new UUIDv7
    assert marker["detail"] == {
        "statement_hash": "sha256:" + hashlib.sha256(line).hexdigest(),
        "bytes": len(line),
    }


def test_marker_never_carries_the_refused_content() -> None:
    line = encode_row({**event(), "source_seq": 3, "sub": "secret-person-42"}).encode("utf-8")
    text = json.dumps(quarantine_marker(SOURCE, delivery_writer(SOURCE), 3, line, QUARANTINE_CODE))
    assert "secret-person-42" not in text
    assert TEMPLATE["azp"] not in text


@pytest.mark.parametrize(
    ("source", "writer", "seq", "line", "code"),
    [
        ("Papaia", "papaia/audit-delivery", 1, b"{}", QUARANTINE_CODE),
        ("", "x/audit-delivery", 1, b"{}", QUARANTINE_CODE),
        ("a" * 64, "a/audit-delivery", 1, b"{}", QUARANTINE_CODE),
        (SOURCE, "papaia-flow/audit-delivery", 0, b"{}", QUARANTINE_CODE),
        (SOURCE, "papaia-flow/audit-delivery", True, b"{}", QUARANTINE_CODE),
        (SOURCE, "papaia-flow/audit-delivery", 1, "{}", QUARANTINE_CODE),
        (SOURCE, "papaia-flow/audit-delivery", 1, b"{}", "invalid submission"),
        (SOURCE, "Not A Writer", 1, b"{}", QUARANTINE_CODE),
    ],
)
def test_marker_refuses_what_the_row_cannot_carry(
    source: str, writer: str, seq: Any, line: Any, code: str
) -> None:
    with pytest.raises(ValueError):
        quarantine_marker(source, writer, seq, line, code)


def test_delivery_writer_names_the_component() -> None:
    assert delivery_writer("mcp-paperless") == "mcp-paperless/audit-delivery"
    with pytest.raises(ValueError):
        delivery_writer("mcp_paperless")


# --- delivery past a refused row ---------------------------------------------------


def test_refused_row_is_quarantined_and_later_rows_are_delivered(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 5)
    spoiled = spoil(db, 3)

    first = writer.deliver_once()
    assert first.ok and first.acknowledged == 2  # rows 1 and 2; papaia-audit stops at 3
    second = writer.deliver_once()
    assert second.ok
    assert (second.sent, second.acknowledged, second.quarantined) == (1, 1, 1)
    third = writer.deliver_once()
    assert third.ok and third.acknowledged == 2
    assert outbox_rows(db) == []

    assert_gapless(ingest, 5)
    stored = ingest.stored[3]
    assert stored["operation"] == "audit_outbox.quarantine"
    assert stored["error_code"] == "audit.invalid_submission"
    assert stored["catalog_id"] == "papaia-flow.audit_outbox"
    assert stored["writer"] == "papaia-flow/audit-delivery"
    digest = hashlib.sha256(spoiled.encode("utf-8")).hexdigest()
    assert stored["detail"] == {"statement_hash": f"sha256:{digest}", "bytes": len(spoiled)}
    ((seq, reason, sha, line, marker),) = entries(db)
    assert (seq, reason, sha, line) == (3, "audit.invalid_submission", digest, spoiled)
    assert {k: v for k, v in stored.items() if k != "seq"} == json.loads(marker)
    # The batch refused at its first row, the marker alone, then the rows after it.
    assert ingest.calls == [[1, 2, 3, 4, 5], [3, 4, 5], [3], [4, 5]]


def test_refused_first_row_of_a_fresh_outbox(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 2)
    spoil(db, 1)
    results = drain(writer)
    assert all(r.ok for r in results)
    assert sum(r.quarantined for r in results) == 1
    assert_gapless(ingest, 2)
    status = writer.status()
    assert (status.depth, status.quarantined, status.quarantine_waiting) == (0, 1, 0)


def test_unsupported_format_holds_and_quarantines_nothing(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 3)
    ingest.refuse[1] = UNSUPPORTED
    for _ in range(3):
        result = writer.deliver_once()
        assert result.error == "rejected"
        assert result.quarantined == 0
    assert entries(db) == []
    assert outbox_rows(db) == [1, 2, 3]
    assert ingest.calls == [[1, 2, 3]] * 3
    del ingest.refuse[1]  # papaia-audit updated: the same row goes through
    assert writer.deliver_once().acknowledged == 3
    assert_gapless(ingest, 3)
    assert ingest.stored[1]["operation"] == TEMPLATE["operation"]


@pytest.mark.parametrize(
    "refusal",
    [GAP, (422, None), (401, None), (403, "audit.invalid_submission"), (500, None), (503, None)],
)
def test_other_refusals_hold(
    db: Path, ingest: FakeIngest, clock: Clock, refusal: tuple[int, str | None]
) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 2)
    ingest.refuse[1] = refusal
    result = writer.deliver_once()
    assert result.error == "rejected"
    assert result.quarantined == 0
    assert entries(db) == []
    assert outbox_rows(db) == [1, 2]
    assert ingest.stored == {}


@pytest.mark.parametrize("reason", ["unreachable", "tls", "bad_response"])
def test_transport_failures_hold(db: Path, clock: Clock, reason: str) -> None:
    class Failing:
        def send(self, body: bytes) -> bytes:
            raise IngestError(reason)  # type: ignore[arg-type]

    writer = make_writer(db, Failing(), clock)
    write(writer, db, 1)
    assert writer.deliver_once().error == reason
    assert entries(db) == []
    assert outbox_rows(db) == [1]


def test_without_a_source_a_refused_row_holds(db: Path, ingest: FakeIngest) -> None:
    writer = AuditWriter(sqlite_connect(db), ingest)
    write(writer, db, 2)
    spoil(db, 1)
    for _ in range(2):
        assert writer.deliver_once().error == "rejected"
    assert entries(db) == []
    assert outbox_rows(db) == [1, 2]


def test_marker_refused_as_well_takes_the_entry_back(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 2)
    spoil(db, 1)
    ingest.refuse_markers = INVALID
    result = writer.deliver_once()
    assert result.error == "rejected"
    assert result.quarantined == 0
    assert entries(db) == []
    assert outbox_rows(db) == [1, 2]
    assert ingest.stored == {}


def test_marker_lost_on_the_way_is_sent_in_place_of_the_row(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 3)
    spoil(db, 1)
    ingest.refuse_markers = (503, None)
    result = writer.deliver_once()
    assert result.error == "rejected"
    ((_, _, _, _, marker),) = entries(db)
    assert writer.status().quarantine_waiting == 1
    ingest.refuse_markers = None
    clock.now += 600
    assert writer.deliver_once().acknowledged == 3  # marker first, then 2 and 3
    assert_gapless(ingest, 3)
    # The marker that was kept, not a new one.
    assert {k: v for k, v in ingest.stored[1].items() if k != "seq"} == json.loads(marker)
    assert len(entries(db)) == 1


def test_marker_refused_later_holds(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 2)
    spoil(db, 1)
    ingest.refuse_markers = (503, None)
    writer.deliver_once()
    ingest.refuse_markers = INVALID
    result = writer.deliver_once()
    assert result.error == "marker_refused"
    assert len(entries(db)) == 1  # kept: the operator sees it
    assert outbox_rows(db) == [1, 2]


# --- breaker and cap ---------------------------------------------------------------


def test_breaker_caps_quarantines_per_hour(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    writer = make_writer(db, ingest, clock, max_per_hour=2)
    write(writer, db, 4)
    for seq in (1, 2, 3):
        spoil(db, seq)
    results = drain(writer)
    assert sum(r.quarantined for r in results) == 2
    assert results[-1].error == "quarantine_limit"
    assert outbox_rows(db) == [3, 4]
    assert ingest.order == [1, 2]
    clock.now += 3600  # entries exactly an hour old still count
    assert writer.deliver_once().error == "quarantine_limit"
    clock.now += 1
    results = drain(writer)
    assert all(r.ok for r in results)
    assert_gapless(ingest, 4)
    assert len(entries(db)) == 3


def test_breaker_survives_a_restart(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    write(make_writer(db, ingest, clock), db, 3)
    for seq in (1, 2):
        spoil(db, seq)
    drain(make_writer(db, ingest, clock, max_per_hour=1))
    restarted = make_writer(db, ingest, clock, max_per_hour=1)
    assert restarted.deliver_once().error == "quarantine_limit"
    assert outbox_rows(db) == [2, 3]


def test_entry_dated_ahead_counts_only_within_the_skew(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = make_writer(db, ingest, clock, max_per_hour=1)
    write(writer, db, 3)
    spoil(db, 1)
    spoil(db, 2)
    assert writer.deliver_once().quarantined == 1
    with closing(sqlite3.connect(db)) as conn:  # as if made by a clock 6 minutes ahead
        conn.execute("UPDATE audit_outbox_breaker SET made_at = '2026-12-10T09:06:00.000Z'")
        conn.commit()
    assert writer.deliver_once().quarantined == 1
    with closing(sqlite3.connect(db)) as conn:  # 4 minutes ahead: within the skew
        conn.execute("UPDATE audit_outbox_breaker SET made_at = '2026-12-10T09:04:00.000Z'")
        conn.commit()
    write(writer, db, 1)
    spoil(db, 4)
    assert writer.deliver_once().acknowledged == 1
    assert writer.deliver_once().error == "quarantine_limit"


def test_entries_taken_back_do_not_count(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    writer = make_writer(db, ingest, clock, max_per_hour=1)
    write(writer, db, 1)
    spoil(db, 1)
    ingest.refuse_markers = INVALID
    for _ in range(3):
        assert writer.deliver_once().error == "rejected"
    assert entries(db) == []
    ingest.refuse_markers = None
    assert writer.deliver_once().quarantined == 1


def breaker_records(db: Path) -> list[tuple[Any, ...]]:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(
            "SELECT kind, source_seq, made_at FROM audit_outbox_breaker ORDER BY made_at, kind"
        ).fetchall()


def test_archive_between_refusals_keeps_the_breaker(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    """A cron job archives after every delivery; the breaker still holds at the third."""
    writer = make_writer(db, ingest, clock, max_per_hour=2)
    write(writer, db, 6)
    for seq in (1, 3, 5):
        spoil(db, seq)
    archived: list[QuarantineEntry] = []
    results = []
    for _ in range(6):
        results.append(writer.deliver_once())
        writer.archive_quarantine(archived.extend)
        clock.now += 60
    assert [r.quarantined for r in results[:4]] == [1, 0, 1, 0]
    assert [r.error for r in results[4:]] == ["quarantine_limit"] * 2
    assert [e.source_seq for e in archived] == [1, 3]
    assert entries(db) == []
    assert [r[:2] for r in breaker_records(db)] == [("quarantine", 1), ("quarantine", 3)]
    clock.now = NOW + 3601  # the first record is older than the hour
    assert writer.deliver_once().quarantined == 1
    writer.archive_quarantine(archived.extend)
    assert [r[:2] for r in breaker_records(db)] == [("quarantine", 3), ("quarantine", 5)]
    assert drain(writer)[-1].ok
    assert_gapless(ingest, 6)


def test_resume_resets_the_breaker(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    writer = make_writer(db, ingest, clock, max_per_hour=1)
    write(writer, db, 4)
    for seq in (1, 2, 3):
        spoil(db, seq)
    assert drain(writer)[-1].error == "quarantine_limit"
    clock.now += 10
    assert writer.resume_breaker("host:ops") == 5  # the audit row of the reset
    assert writer.unbacked_resumes() == []
    clock.now += 10
    assert writer.deliver_once().quarantined == 1  # row 2 at once, not after the hour
    writer.archive_quarantine(lambda found: None)
    assert writer.deliver_once().error == "quarantine_limit"  # counts again from the reset
    clock.now += 10
    writer.resume_breaker("host:ops")
    results = drain(writer)
    assert results[0].quarantined == 1
    assert results[-1].sent == 0
    assert_gapless(ingest, 6)
    rows = [ingest.stored[seq] for seq in (5, 6)]
    assert [row["operation"] for row in rows] == ["audit_quarantine.resume"] * 2
    assert rows[0]["sub"] == "host:ops"
    assert rows[0]["object_ref"] == {"type": "audit_quarantine", "id": SOURCE}
    assert writer.unbacked_resumes() == []  # delivered: within the counter


def test_resume_dated_ahead_counts_only_within_the_skew(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = make_writer(db, ingest, clock, max_per_hour=1)
    write(writer, db, 3)
    spoil(db, 1)
    spoil(db, 2)
    assert drain(writer)[-1].error == "quarantine_limit"
    writer.resume_breaker("host:ops")
    with closing(sqlite3.connect(db)) as conn:  # a clock 6 minutes ahead
        conn.execute(
            "UPDATE audit_outbox_breaker SET made_at = '2026-12-10T09:06:00.000Z'"
            " WHERE kind = 'resume'"
        )
        conn.commit()
    assert writer.deliver_once().error == "quarantine_limit"
    clock.now += 120  # now the resume lies within the skew
    assert writer.deliver_once().quarantined == 1


def test_resume_without_its_record_writes_no_row(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 1)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("DROP TABLE audit_outbox_breaker")
        conn.commit()
    with pytest.raises(OutboxError, match="audit_outbox_breaker is missing"):
        writer.resume_breaker("host:ops")
    assert outbox_rows(db) == [1]
    assert write(writer, db, 1) == [2]  # no number was used


def test_resume_needs_a_source_and_an_account(db: Path, ingest: FakeIngest) -> None:
    with pytest.raises(OutboxError):
        AuditWriter(sqlite_connect(db), ingest).resume_breaker("host:ops")
    with pytest.raises(ValueError, match="sub"):
        make_writer(db, ingest, Clock()).resume_breaker("")
    assert outbox_rows(db) == []


def test_resume_row_is_the_cores() -> None:
    row = resume_row(
        SOURCE, sub="host:ops", correlation_id=TEMPLATE["correlation_id"], time=TEMPLATE["time"]
    )
    assert row == {
        "format": "papaia.audit/1",
        "time": TEMPLATE["time"],
        "correlation_id": TEMPLATE["correlation_id"],
        "writer": f"{SOURCE}/audit-quarantine",
        "role": "caller",
        "sub": "host:ops",
        "identity_kind": None,
        "service_account": None,
        "azp": None,
        "aud": None,
        "origin_azp": None,
        "origin_source": None,
        "origin_asserted_by": None,
        "context": None,
        "catalog_id": None,
        "operation": "audit_quarantine.resume",
        "effect": "write",
        "object_ref": {"type": "audit_quarantine", "id": SOURCE},
        "data_class": None,
        "result": "allowed",
        "error_code": None,
        "client_ip": None,
        "detail": None,
        "event": "config_changed",
    }
    validate_event({**row, "source_seq": 1}, stage="submission")
    assert resume_row(SOURCE, sub="host:ops", correlation_id=" ")["correlation_id"] != " "


def test_unbacked_resume_record_is_reported(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 2)
    seq = writer.resume_breaker("host:ops")
    with closing(sqlite3.connect(db)) as conn:
        conn.executemany(
            "INSERT INTO audit_outbox_breaker (kind, source_seq, made_at, correlation_id)"
            " VALUES ('resume', ?, ?, ?)",
            [
                (2, "2026-12-10T09:00:01.000Z", TEMPLATE["correlation_id"]),  # not a resume row
                (99, "2026-12-10T09:00:02.000Z", None),  # beyond the counter
            ],
        )
        conn.commit()
    assert writer.unbacked_resumes() == ["2026-12-10T09:00:01.000Z", "2026-12-10T09:00:02.000Z"]
    (body,) = [b for s_, b in _bodies(db) if s_ == seq]
    correlation = json.loads(body)["correlation_id"]
    assert resume_backed(seq, correlation, body, 3, 1)
    assert not resume_backed(seq, "other", body, 3, 1)
    assert not resume_backed(seq, correlation, "not json", 3, 1)
    assert not resume_backed(seq, correlation, "[]", 3, 1)
    assert resume_backed(2, None, None, 3, 3)  # delivered, below the first waiting row
    assert not resume_backed(3, None, None, 3, 3)
    assert not resume_backed(4, None, None, 3, None)


def _bodies(db: Path) -> list[tuple[int, str]]:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute("SELECT source_seq, body FROM audit_outbox").fetchall()


@pytest.mark.parametrize("state", [True, "raises"])
def test_upgrade_underway_holds(
    db: Path, ingest: FakeIngest, clock: Clock, state: bool | str
) -> None:
    def underway() -> bool:
        if state == "raises":
            raise OSError("lock file unreadable")
        return bool(state)

    writer = make_writer(db, ingest, clock, upgrade_underway=underway, max_per_hour=0)
    write(writer, db, 2)
    spoil(db, 1)
    assert writer.deliver_once().error == "upgrade_underway"  # before the breaker
    assert entries(db) == []
    assert outbox_rows(db) == [1, 2]


@pytest.mark.parametrize("where", ["state_dir", "env"])
def test_write_lock_of_the_core_holds_by_default(
    db: Path,
    ingest: FakeIngest,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
) -> None:
    state = db.parent / "state"
    state.mkdir()
    if where == "env":
        monkeypatch.setenv("PAPAIA_HALT_DIR", str(state))
        writer = make_writer(db, ingest, clock)
    else:
        monkeypatch.delenv("PAPAIA_HALT_DIR", raising=False)
        writer = make_writer(db, ingest, clock, state_dir=state)
    write(writer, db, 2)
    spoil(db, 1)
    lock = {
        "schema": "papaia.write-lock/1",
        "active": True,
        "since": 1_790_000_000,
        "upgrade_id": "0b9a4c0e-8d47-4b0a-9a51-1f2c3d4e5f60",
        "from": "1.8.0",
        "to": "1.10.0",
        "message": "The installation is being updated.",
    }
    (state / "write-lock.json").write_text(json.dumps(lock))
    assert writer.deliver_once().error == "upgrade_underway"
    (state / "write-lock.json").write_text("{")  # unusable: on
    assert writer.deliver_once().error == "upgrade_underway"
    (state / "write-lock.json").unlink()
    assert all(r.ok for r in drain(writer))
    assert_gapless(ingest, 2)


def test_without_a_state_folder_there_is_no_update_hold(
    db: Path, ingest: FakeIngest, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("PAPAIA_HALT_DIR", raising=False)
    assert QuarantinePolicy().upgrade_is_underway() is False
    monkeypatch.setenv("PAPAIA_HALT_DIR", "/nonexistent/state")  # named, not mounted: on
    assert QuarantinePolicy().upgrade_is_underway() is True
    # The callable replaces the default check.
    assert QuarantinePolicy(upgrade_underway=lambda: False).upgrade_is_underway() is False


def test_without_an_update_signal_the_quarantine_warns_once(
    db: Path,
    ingest: FakeIngest,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("PAPAIA_HALT_DIR", raising=False)
    assert QuarantinePolicy().sees_updates() is False
    assert QuarantinePolicy(state_dir="/srv/state").sees_updates() is True
    # An empty folder names no folder, for the hold and for the warning alike.
    assert QuarantinePolicy(state_dir="").sees_updates() is False
    assert QuarantinePolicy(upgrade_underway=lambda: False).sees_updates() is True
    writer = make_writer(db, ingest, clock)
    write(writer, db, 4)
    spoil(db, 2)
    spoil(db, 3)
    with caplog.at_level(logging.WARNING, logger="papaia_kit.audit"):
        drain(writer)
    # Quarantined as before; the missing signal is said once per writer.
    assert [entry[0] for entry in entries(db)] == [2, 3]
    assert caplog.text.count("audit quarantine without an update signal") == 1
    assert "no_update_signal" in caplog.text
    assert_gapless(ingest, 4)
    monkeypatch.setenv("PAPAIA_HALT_DIR", "/srv/state")
    assert QuarantinePolicy().sees_updates() is True


def test_finished_upgrade_lets_the_quarantine_go_on(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    underway = [True]
    writer = make_writer(db, ingest, clock, upgrade_underway=lambda: underway[0])
    write(writer, db, 2)
    spoil(db, 1)
    assert writer.deliver_once().error == "upgrade_underway"
    underway[0] = False
    assert all(r.ok for r in drain(writer))
    assert_gapless(ingest, 2)


def test_cap_holds_at_the_refused_row_and_delivers_up_to_it(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    probe = make_writer(db, ingest, clock)
    write(probe, db, 5)
    line = spoil(db, 2).encode()
    spoil(db, 4)
    marker = encode_row(
        quarantine_marker(SOURCE, delivery_writer(SOURCE), 2, line, QUARANTINE_CODE)
    )
    one_entry = len(line) + len(marker.encode())
    writer = make_writer(db, ingest, clock, max_bytes=one_entry + one_entry // 2)
    results = drain(writer)
    assert results[-1].error == "quarantine_full"
    assert ingest.order == [1, 2, 3]
    assert outbox_rows(db) == [4, 5]
    archived: list[QuarantineEntry] = []
    assert writer.archive_quarantine(archived.extend) == 1
    assert [e.source_seq for e in archived] == [2]
    assert all(r.ok for r in drain(writer))
    assert_gapless(ingest, 5)


def test_zero_turns_quarantining_off(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    writer = make_writer(db, ingest, clock, max_per_hour=0)
    write(writer, db, 1)
    spoil(db, 1)
    assert writer.deliver_once().error == "quarantine_limit"
    assert entries(db) == []


@pytest.mark.parametrize("source", ["Not-A-Source", "", "a" * 64, "mcp_paperless"])
def test_source_name_is_checked(db: Path, ingest: FakeIngest, source: str) -> None:
    with pytest.raises(ValueError):
        AuditWriter(sqlite_connect(db), ingest, source=source)


@pytest.mark.parametrize("limits", [{"max_per_hour": -1}, {"max_bytes": True}, {"max_bytes": 1.5}])
def test_quarantine_limits_are_checked(limits: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        QuarantinePolicy(**limits)


def test_default_limits_are_the_cores() -> None:
    assert QuarantinePolicy().max_per_hour == 3
    assert QuarantinePolicy().max_bytes == 64 * 1024 * 1024


# --- crash safety ------------------------------------------------------------------


class CrashOnMarker:
    """Delivers through ``ingest`` and dies when the marker is sent: before (``before``) or
    after papaia-audit stored it (``after``)."""

    def __init__(self, ingest: FakeIngest, when: str) -> None:
        self.ingest, self.when = ingest, when

    def send(self, body: bytes) -> bytes:
        if b"audit_outbox.quarantine" in body:
            if self.when == "before":
                raise Crash
            self.ingest.send(body)
            raise Crash
        return self.ingest.send(body)


@pytest.mark.parametrize("when", ["before", "after"])
def test_crash_while_the_marker_is_sent(
    db: Path, ingest: FakeIngest, clock: Clock, when: str
) -> None:
    write(make_writer(db, ingest, clock), db, 3)
    spoil(db, 2)
    crashing = make_writer(db, CrashOnMarker(ingest, when), clock)
    with pytest.raises(Crash):
        drain(crashing)
    assert outbox_rows(db) == [2, 3]
    assert len(entries(db)) == 1  # the entry was committed before the marker left

    restarted = make_writer(db, ingest, clock)
    assert all(r.ok for r in drain(restarted))
    assert_gapless(ingest, 3)
    assert len(entries(db)) == 1
    assert ingest.stored[2]["operation"] == "audit_outbox.quarantine"


class CrashingCommit(sqlite3.Connection):
    """A connection that dies at its first commit after the quarantine insert."""

    inserted = False

    def commit(self) -> None:
        if self.inserted:
            raise Crash
        super().commit()

    def watch(self, sql: str) -> None:
        self.inserted = self.inserted or sql.startswith("INSERT INTO audit_outbox_quarantine")


def test_crash_before_the_entry_is_committed(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    write(make_writer(db, ingest, clock), db, 2)
    spoil(db, 1)

    @contextmanager
    def connect() -> Iterator[CrashingCommit]:
        with closing(sqlite3.connect(db, factory=CrashingCommit)) as conn:
            conn.set_trace_callback(conn.watch)
            yield conn

    with pytest.raises(Crash):
        AuditWriter(connect, ingest, source=SOURCE, quarantine=policy(clock)).deliver_once()
    assert entries(db) == []  # rolled back with the process
    restarted = make_writer(db, ingest, clock)
    assert all(r.ok for r in drain(restarted))
    assert_gapless(ingest, 2)
    assert len(entries(db)) == 1


_CHILD = """
import os, sys
from papaia_kit.audit.transport import IngestError
from papaia_kit.audit.writer import FileAuditWriter

class DiesOnMarker:
    def send(self, body):
        if b"audit_outbox.quarantine" in body:
            os._exit(0)  # killed after the entry was committed, before the marker left
        raise IngestError("rejected", "status 422 audit.invalid_submission",
                          status=422, code="audit.invalid_submission")

FileAuditWriter(sys.argv[1], DiesOnMarker(), source="mcp-paperless").deliver_once()
raise SystemExit("the marker was never sent")
"""


def test_killed_process_resumes_with_the_marker(tmp_path: Path, ingest: FakeIngest) -> None:
    path = tmp_path / "audit" / "outbox.sqlite3"
    writer = FileAuditWriter(path, ingest, source="mcp-paperless")
    writer.record(event())
    writer.record(event())
    spoil(path, 1)
    subprocess.run([sys.executable, "-c", _CHILD, str(path)], check=True)
    assert len(entries(path)) == 1
    assert outbox_rows(path) == [1, 2]

    restarted = FileAuditWriter(path, ingest, source="mcp-paperless")
    assert restarted.deliver_once().acknowledged == 2
    assert_gapless(ingest, 2)
    assert ingest.stored[1]["writer"] == "mcp-paperless/audit-delivery"
    assert restarted.status() == OutboxStatus(0, None, 1, 0)


def test_a_second_run_sends_the_entry_of_the_first(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    write(make_writer(db, ingest, clock), db, 2)
    spoil(db, 1)
    first = make_writer(db, ingest, clock)

    class Interleaved:
        """While the second run's batch is on its way, the first run quarantines the row
        and loses its marker; then papaia-audit refuses the second run's batch."""

        def send(self, body: bytes) -> bytes:
            if b"audit_outbox.quarantine" not in body and not entries(db):
                ingest.refuse_markers = (503, None)
                first.deliver_once()
                ingest.refuse_markers = None
            return ingest.send(body)

    second = make_writer(db, Interleaved(), clock)
    results = drain(second)
    assert all(r.ok for r in results)
    assert results[0].quarantined == 1
    ((_, _, _, _, marker),) = entries(db)
    assert {k: v for k, v in ingest.stored[1].items() if k != "seq"} == json.loads(marker)
    assert_gapless(ingest, 2)


def test_take_back_removes_only_the_exact_entry(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    write(make_writer(db, ingest, clock), db, 1)
    spoil(db, 1)

    class ChangesTheEntry:
        """Another hand replaces the entry while the marker is refused."""

        def send(self, body: bytes) -> bytes:
            if b"audit_outbox.quarantine" in body:
                with sqlite3.connect(db) as conn:
                    conn.execute("UPDATE audit_outbox_quarantine SET marker = marker || ' '")
                raise IngestError("rejected", status=422, code="audit.invalid_submission")
            return ingest.send(body)

    writer = make_writer(db, ChangesTheEntry(), clock)
    assert writer.deliver_once().error == "rejected"
    assert len(entries(db)) == 1  # not the entry this run made: it stays


def test_entry_for_a_row_that_changed_is_not_made(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    write(make_writer(db, ingest, clock), db, 2)
    spoil(db, 1)

    class Delivered:
        """A second delivery takes the row away between the refusal and the entry."""

        def send(self, body: bytes) -> bytes:
            with sqlite3.connect(db) as conn:
                conn.execute("DELETE FROM audit_outbox WHERE source_seq = 1")
            raise IngestError("rejected", status=422, code="audit.invalid_submission")

    result = make_writer(db, Delivered(), clock).deliver_once()
    assert (result.ok, result.sent, result.quarantined) == (True, 0, 0)
    assert entries(db) == []


# --- concurrency ------------------------------------------------------------------


class LockedIngest:
    def __init__(self, ingest: FakeIngest) -> None:
        self.ingest = ingest
        self.lock = threading.Lock()

    def send(self, body: bytes) -> bytes:
        with self.lock:
            return self.ingest.send(body)


def test_two_loops_and_a_writer_stay_gapless(tmp_path: Path, ingest: FakeIngest) -> None:
    db = tmp_path / "busy.db"
    shared = LockedIngest(ingest)

    @contextmanager
    def connect() -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(db, timeout=30)) as conn:
            yield conn

    def writer() -> AuditWriter:
        return AuditWriter(
            connect,
            shared,
            source=SOURCE,
            batch_size=7,
            quarantine=QuarantinePolicy(max_per_hour=10),
        )

    writer().ensure_schema()
    refused = {5, 6, 23, 40}
    total = 60
    written = threading.Event()
    errors: list[BaseException] = []

    def produce() -> None:
        source = writer()
        try:
            with closing(sqlite3.connect(db, timeout=30)) as conn:
                for n in range(1, total + 1):
                    source.write(conn, event())
                    if n in refused:
                        # Refused at ingest, though written: spoiled in the same transaction.
                        (body,) = conn.execute(
                            "SELECT body FROM audit_outbox WHERE source_seq = ?", (n,)
                        ).fetchone()
                        row = {**json.loads(body), "sub": None}
                        conn.execute(
                            "UPDATE audit_outbox SET body = ? WHERE source_seq = ?",
                            (encode_row(row), n),
                        )
                    conn.commit()
        except BaseException as error:  # noqa: BLE001 - reported below
            errors.append(error)
        finally:
            written.set()

    def deliver() -> None:
        loop = writer()
        try:
            while not (written.is_set() and len(ingest.stored) >= total) and not errors:
                try:
                    loop.deliver_once()
                except sqlite3.OperationalError:
                    continue  # database locked by the other loop or the writer
        except BaseException as error:  # noqa: BLE001 - reported below
            errors.append(error)

    threads = [threading.Thread(target=deliver) for _ in range(2)]
    threads.append(threading.Thread(target=produce))
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not errors
    assert not any(t.is_alive() for t in threads)
    assert_gapless(ingest, total)
    assert [e[0] for e in entries(db)] == sorted(refused)
    for n in refused:
        assert ingest.stored[n]["operation"] == "audit_outbox.quarantine"
    assert outbox_rows(db) == []


# --- status and archive -------------------------------------------------------------


def test_status_reports_age_and_quarantine(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    writer = make_writer(db, ingest, clock)
    status = writer.status()
    assert status == OutboxStatus(0, None, 0, 0)
    assert status.age_seconds() is None
    with closing(sqlite3.connect(db)) as conn:
        writer.write(conn, event(time="2026-12-10T08:58:00.500Z"))
        writer.write(conn, event(time="2026-12-10T08:59:00.000Z"))
        conn.commit()
    spoil(db, 1)
    ingest.refuse_markers = (503, None)
    writer.deliver_once()
    status = writer.status()
    assert (status.depth, status.quarantined, status.quarantine_waiting) == (2, 1, 1)
    assert status.age_seconds(datetime.fromtimestamp(NOW, UTC)) == 119
    assert status.age_seconds(datetime(2026, 12, 10, 8, 0, tzinfo=UTC)) == 0
    assert OutboxStatus(1, "not a time").age_seconds() is None


def test_status_of_an_outbox_from_before_the_quarantine(tmp_path: Path, ingest: Any) -> None:
    db = tmp_path / "old.db"
    with closing(sqlite3.connect(db)) as conn:
        for statement in (
            "CREATE TABLE audit_outbox_state (id INTEGER PRIMARY KEY, last_source_seq INTEGER)",
            "INSERT INTO audit_outbox_state VALUES (1, 0)",
            "CREATE TABLE audit_outbox (source_seq INTEGER PRIMARY KEY, created_at TEXT,"
            " body TEXT)",
        ):
            conn.execute(statement)
        conn.commit()
    writer = AuditWriter(sqlite_connect(db), ingest)
    write(writer, db, 1)
    assert writer.status() == OutboxStatus(1, TEMPLATE["time"], 0, 0)
    assert writer.quarantine_entries() == []
    assert writer.archive_quarantine(lambda found: None) == 0
    assert writer.deliver_once().ok  # a writer without source needs no quarantine table


# --- a quarantine the source's database does not provide ----------------------------


def drop(db: Path, table: str) -> None:
    with closing(sqlite3.connect(db)) as conn:
        conn.execute(f"DROP TABLE {table}")
        conn.commit()


@pytest.mark.parametrize("table", ["audit_outbox_quarantine", "audit_outbox_breaker"])
def test_missing_table_holds_and_names_it(
    db: Path, ingest: FakeIngest, clock: Clock, caplog: pytest.LogCaptureFixture, table: str
) -> None:
    """A migration that did not add the tables: rows go on, a refused row waits."""
    writer = make_writer(db, ingest, clock)
    write(writer, db, 4)
    spoil(db, 3)
    drop(db, table)
    with caplog.at_level(logging.WARNING, logger="papaia_kit.audit"):
        results = drain(writer) + drain(writer)
    assert [(r.acknowledged, r.error) for r in results] == [
        (2, None),
        (0, "quarantine_unavailable"),
        (0, "quarantine_unavailable"),
    ]
    assert outbox_rows(db) == [3, 4]
    assert caplog.text.count(f"audit quarantine unavailable: {table} is missing") == 1
    assert "outbox_unavailable" not in caplog.text
    if table == "audit_outbox_breaker":
        assert entries(db) == []  # the entry was rolled back with its record


class DeniedError(Exception):
    """psycopg's InsufficientPrivilege, as far as the writer reads it."""

    sqlstate = "42501"


class DeniedConnection(AsyncSqliteConnection):
    """A database role without INSERT on the breaker's table."""

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> AsyncSqliteResult:
        if sql.startswith("INSERT INTO audit_outbox_breaker"):
            raise DeniedError("permission denied for table audit_outbox_breaker")
        return await super().execute(sql, params)


def test_missing_grant_holds_and_names_it(
    db: Path, ingest: FakeIngest, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    @asynccontextmanager
    async def connect() -> AsyncIterator[DeniedConnection]:
        with closing(sqlite3.connect(db)) as conn:
            yield DeniedConnection(conn)

    writer = AsyncAuditWriter(
        connect, AsyncFakeIngest(ingest), source=SOURCE, quarantine=policy(clock)
    )
    write(make_writer(db, ingest, clock), db, 2)
    spoil(db, 1)
    with caplog.at_level(logging.WARNING, logger="papaia_kit.audit"):
        result = asyncio.run(writer.deliver_once())
    assert result.error == "quarantine_unavailable"
    assert entries(db) == []
    assert outbox_rows(db) == [1, 2]
    assert "audit_outbox_breaker is not granted (SELECT, INSERT and DELETE needed)" in caplog.text
    with pytest.raises(OutboxError, match="audit_outbox_breaker is not granted"):
        asyncio.run(writer.resume_breaker("host:ops"))
    assert outbox_rows(db) == [1, 2]  # the reset's row was rolled back


class UnreadableQuarantine(AsyncSqliteConnection):
    """A role with the tables but without SELECT on them (monitoring, doctor)."""

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> AsyncSqliteResult:
        if "FROM audit_outbox_quarantine q" in sql or "FROM audit_outbox_breaker b" in sql:
            table = "audit_outbox_quarantine" if "quarantine q" in sql else "audit_outbox_breaker"
            raise DeniedError(f"permission denied for table {table}")
        return await super().execute(sql, params)


@pytest.mark.parametrize("source", [SOURCE, None])
def test_status_without_select_grant_reports_no_quarantine(
    db: Path, ingest: FakeIngest, caplog: pytest.LogCaptureFixture, source: str | None
) -> None:
    @asynccontextmanager
    async def connect() -> AsyncIterator[UnreadableQuarantine]:
        with closing(sqlite3.connect(db)) as conn:
            yield UnreadableQuarantine(conn)

    writer = AsyncAuditWriter(connect, AsyncFakeIngest(ingest), source=source)
    write(AuditWriter(sqlite_connect(db), ingest), db, 2)

    async def scenario() -> tuple[OutboxStatus, list[QuarantineEntry], list[str]]:
        return (
            await writer.status(),
            await writer.quarantine_entries(),
            await writer.unbacked_resumes(),
        )

    with caplog.at_level(logging.WARNING, logger="papaia_kit.audit"):
        status, found, unbacked = asyncio.run(scenario())
        asyncio.run(writer.status())
    assert status == OutboxStatus(2, TEMPLATE["time"], 0, 0)
    assert (found, unbacked) == ([], [])
    assert caplog.text.count("audit_outbox_quarantine is not granted") == 1
    assert caplog.text.count("audit_outbox_breaker is not granted") == 1


class NoRollbackConnection:
    """An adapter with execute() and commit() only (as one over asyncpg)."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.raw = conn

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> AsyncSqliteResult:
        return AsyncSqliteResult(self.raw.execute(sql, params))

    async def commit(self) -> None:
        self.raw.commit()


def test_adapter_without_rollback_delivers_and_quarantines_nothing(
    db: Path, ingest: FakeIngest, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    @asynccontextmanager
    async def connect() -> AsyncIterator[NoRollbackConnection]:
        with closing(sqlite3.connect(db)) as conn:
            yield NoRollbackConnection(conn)

    writer = AsyncAuditWriter(
        connect, AsyncFakeIngest(ingest), source=SOURCE, quarantine=policy(clock)
    )
    plain = AsyncAuditWriter(connect, AsyncFakeIngest(ingest))

    async def scenario() -> list[Any]:
        async with connect() as conn:
            for _ in range(3):
                await writer.write(conn, event())
                await conn.commit()
        spoil(db, 2)
        results: list[Any] = [await writer.deliver_once() for _ in range(3)]
        with pytest.raises(OutboxError, match="has no rollback"):
            await writer.resume_breaker("host:ops")
        results.append(await plain.status())
        return results

    with caplog.at_level(logging.WARNING, logger="papaia_kit.audit"):
        first, second, third, status = asyncio.run(scenario())
    assert (first.acknowledged, second.error, third.error) == (
        1,
        "quarantine_unavailable",
        "quarantine_unavailable",
    )
    assert caplog.text.count("the database connection has no rollback()") == 1
    assert entries(db) == []
    assert outbox_rows(db) == [2, 3]  # the reset wrote no row
    assert status.depth == 2


def test_other_database_errors_are_no_quarantine_problem(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    class OtherError(Exception):
        pgcode = "40001"

    class Psycopg2DeniedError(Exception):
        pgcode = "42501"

    writer = make_writer(db, ingest, clock)
    core = writer._core
    assert core.quarantine_problem(OtherError("serialization failure")) is None
    assert core.quarantine_problem(Psycopg2DeniedError("permission denied")) == (
        "audit_outbox_quarantine or audit_outbox_breaker is not granted"
        " (SELECT, INSERT and DELETE needed)"
    )
    plain = AuditWriter(sqlite_connect(db), ingest)._core
    assert plain.quarantine_problem(Psycopg2DeniedError("permission denied")) is None


def test_archive_moves_only_entries_whose_marker_was_taken(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 3)
    spoil(db, 1)
    spoil(db, 3)
    assert writer.deliver_once().quarantined == 1
    assert writer.deliver_once().acknowledged == 1
    ingest.refuse_markers = (503, None)
    assert writer.deliver_once().error == "rejected"  # row 3: entry made, marker not taken
    assert [(e.source_seq, e.delivered) for e in writer.quarantine_entries()] == [
        (1, True),
        (3, False),
    ]

    def refuse(found: Sequence[QuarantineEntry]) -> None:
        raise OSError("disk full")

    with pytest.raises(OSError):
        writer.archive_quarantine(refuse)
    assert len(entries(db)) == 2

    archived: list[QuarantineEntry] = []
    assert writer.archive_quarantine(archived.extend) == 1
    (entry,) = archived
    assert entry.source_seq == 1
    assert hashlib.sha256(entry.line.encode()).hexdigest() == entry.sha256
    assert json.loads(entry.marker)["detail"]["statement_hash"] == f"sha256:{entry.sha256}"
    assert [e[0] for e in entries(db)] == [3]
    assert writer.status().quarantined == 1


def test_quarantine_is_logged_without_content(
    db: Path, ingest: FakeIngest, clock: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 1)
    spoiled = spoil(db, 1)
    with caplog.at_level(logging.DEBUG, logger="papaia_kit.audit"):
        drain(writer)
    assert "quarantined: source_seq 1 (audit.invalid_submission)" in caplog.text
    assert TEMPLATE["correlation_id"] not in caplog.text
    assert TEMPLATE["azp"] not in caplog.text
    assert hashlib.sha256(spoiled.encode()).hexdigest() not in caplog.text


# --- async writer and file writer -----------------------------------------------------


def test_async_writer_quarantines_and_takes_back(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = AsyncAuditWriter(
        async_sqlite_connect(db), AsyncFakeIngest(ingest), source=SOURCE, quarantine=policy(clock)
    )
    write(make_writer(db, ingest, clock), db, 3)
    spoil(db, 2)

    async def scenario() -> None:
        assert (await writer.deliver_once()).acknowledged == 1
        ingest.refuse_markers = INVALID
        assert (await writer.deliver_once()).error == "rejected"
        assert entries(db) == []
        ingest.refuse_markers = (503, None)
        assert (await writer.deliver_once()).error == "rejected"
        ingest.refuse_markers = INVALID
        assert (await writer.deliver_once()).error == "marker_refused"
        ingest.refuse_markers = None
        assert (await writer.deliver_once()).acknowledged == 2
        status = await writer.status()
        assert (status.depth, status.quarantined, status.quarantine_waiting) == (0, 1, 0)
        assert [e.source_seq for e in await writer.quarantine_entries()] == [2]
        archived: list[QuarantineEntry] = []
        threads: list[threading.Thread] = []

        def store(found: Sequence[QuarantineEntry]) -> None:
            threads.append(threading.current_thread())
            archived.extend(found)

        # The test connection reports no rowcount, as some async drivers.
        assert await writer.archive_quarantine(store) == 1
        assert threads != [threading.main_thread()]  # not on the event loop
        assert (await writer.status()).quarantined == 0
        assert await writer.resume_breaker("host:ops") == 4
        assert await writer.unbacked_resumes() == []

    asyncio.run(scenario())
    assert_gapless(ingest, 3)


def test_async_writer_quarantines_once(db: Path, ingest: FakeIngest, clock: Clock) -> None:
    writer = AsyncAuditWriter(
        async_sqlite_connect(db),
        AsyncFakeIngest(ingest),
        source=SOURCE,
        quarantine=policy(clock, max_per_hour=1),
    )
    write(make_writer(db, ingest, clock), db, 3)
    spoil(db, 1)
    spoil(db, 2)

    async def scenario() -> list[Any]:
        return [await writer.deliver_once() for _ in range(3)]

    first, second, third = asyncio.run(scenario())
    assert first.quarantined == 1
    assert second.error == third.error == "quarantine_limit"
    assert outbox_rows(db) == [2, 3]


def test_run_loop_goes_on_right_after_a_quarantine(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = AuditWriter(
        sqlite_connect(db), ingest, source=SOURCE, quarantine=policy(clock), idle_interval=30.0
    )
    write(writer, db, 3)
    spoil(db, 1)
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
    assert_gapless(ingest, 3)  # no idle wait between the marker and the next batch


# --- what the marker meets at ingest -------------------------------------------------


def test_ingest_runs_the_real_checks_on_the_marker(
    db: Path, ingest: FakeIngest, clock: Clock
) -> None:
    writer = make_writer(db, ingest, clock)
    write(writer, db, 1)
    spoil(db, 1)
    drain(writer)
    (marker_body,) = [b for b in ingest.bodies if b"audit_outbox.quarantine" in b]
    (line,) = marker_body.decode().splitlines()
    validate_event(json.loads(line), stage="submission")
    assert len(line.encode()) <= 16 * 1024


@pytest.mark.parametrize(
    "source",
    ["papaia-flow", "papaia-studio", "papaia-data", "papaia-assist", "mcp-paperless", "x" * 63],
)
def test_marker_of_every_source_name_passes(source: str) -> None:
    marker = quarantine_marker(source, delivery_writer(source), 9, b"{}", QUARANTINE_CODE)
    validate_event(marker, stage="submission")


def test_migration_in_the_contract_is_outbox_ddl() -> None:
    text = (REPO_ROOT / "contract/audit.md").read_text("utf-8")
    block = text.split("```sql\n", 1)[1].split("```", 1)[0]
    documented = [" ".join(s.split()) for s in block.split(";") if "CREATE TABLE" in s]
    expected = [" ".join(s.split()) for s in outbox_ddl("postgres")[-2:]]
    normalise = str.maketrans("", "", " ")
    assert [d.translate(normalise) for d in documented] == [
        e.translate(normalise) for e in expected
    ]
