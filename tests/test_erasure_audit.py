"""papaia.audit/1 rows for erasure journal writes, deliveries and replays (PLT-19)."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from papaia_kit.audit import event_names, validate_event
from papaia_kit.audit.outbox import prepare_row
from papaia_kit.audit.writer import FileAuditWriter
from papaia_kit.erasure import (
    ErasureJournal,
    ErasureKey,
    JournalEntry,
    JournalUnavailableError,
    Kind,
    LifecycleHandler,
    ReplayResult,
    ReplayTrigger,
    StartGate,
    erasure_replayed_event,
    replay,
)

KEY = ErasureKey(hashlib.sha256(b"test-installation-key").digest())
ANNA = "8f14e45f-ceea-467a-9a3c-2b1e7f6d4c10"
CID = "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b"
OBJECT_REF = "memory:canary-7f3a"
REASON = "art17"

JOURNAL_EVENTS = (
    "erasure_journaled",
    "erasure_journal_flushed",
    "erasure_renumbering_acknowledged",
)


class FixedClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 20, 9, 30, 0, 123456, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


class Places:
    """Target, local copy and mirror; the target can be unmounted and the local copy restored."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.target = root / "backup" / "erasure-journal"
        self.local = root / "papaia-erasure"
        self.mirror = root / "offsite" / "erasure-journal"
        for d in (self.target, self.local, self.mirror):
            d.mkdir(parents=True)

    def unmount_target(self) -> None:
        self.target.rename(self.target.with_name("unmounted"))

    def mount_target(self) -> None:
        self.target.with_name("unmounted").rename(self.target)

    def snapshot_local(self) -> Path:
        copy = self.root / "local-snapshot"
        shutil.copytree(self.local, copy)
        return copy

    def restore_local(self, snapshot: Path) -> None:
        shutil.rmtree(self.local)
        shutil.copytree(snapshot, self.local)


@pytest.fixture
def places(tmp_path: Path) -> Places:
    return Places(tmp_path)


def make_journal(
    places: Places,
    rows: list[dict[str, object]],
    *,
    module: str = "assist",
    mirror: bool = False,
) -> ErasureJournal:
    return ErasureJournal(
        module,
        key=KEY,
        target_dir=places.target,
        local_dir=places.local,
        mirror_dir=places.mirror if mirror else None,
        audit=rows.append,
        writer=module,
        clock=FixedClock(),
    )


def erase(journal: ErasureJournal, object_ref: str = OBJECT_REF, **kwargs: Any) -> JournalEntry:
    return journal.record(Kind.ERASE, object_ref=object_ref, sub=ANNA, reason=REASON, **kwargs)


def assert_no_content(row: dict[str, object], *entries: JournalEntry) -> None:
    """No sub, no subject reference and no journal content in any field of the row."""
    assert row.get("sub") is None
    text = json.dumps(row)
    assert ANNA not in text
    assert KEY.subject_ref(ANNA) not in text
    for entry in entries:
        assert entry.subject_ref not in text
        assert entry.object_ref not in text
        assert entry.id not in text
        assert f'"{entry.reason}"' not in text


def assert_valid(rows: list[dict[str, object]]) -> None:
    for row in rows:
        assert "source_seq" not in row
        validate_event({**row, "source_seq": 1})
        prepare_row(row, 1)  # what AuditWriter.write runs before the outbox insert


# --- the schema knows the rows ----------------------------------------------------


def test_journal_events_are_audit_events() -> None:
    names = event_names()
    for name in (*JOURNAL_EVENTS, "erasure_replayed"):
        assert name in names, name


# --- record ---------------------------------------------------------------------


def test_record_writes_one_row_without_content(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    first = erase(journal, correlation_id=CID)
    second = journal.record(
        Kind.ERASE_SUBJECT, object_ref="person", sub=ANNA, reason="user_request", correlation_id=CID
    )
    assert len(rows) == 2
    assert_valid(rows)
    for row, entry in zip(rows, (first, second), strict=True):
        assert row["event"] == "erasure_journaled"
        assert row["result"] == "allowed"
        assert row["correlation_id"] == CID
        assert row["writer"] == "assist"
        assert row["object_ref"] == {"type": "erasure_journal", "id": "assist"}
        assert row["identity_kind"] is None
        assert row["error_code"] is None
        assert row["detail"] == {
            "kind": entry.kind.value,
            "seq": entry.seq,
            "delivered": 1,
            "renumbered": 0,
        }
        assert_no_content(row, first, second)


def test_record_without_correlation_id_gets_a_new_one(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    erase(journal)
    erase(journal, object_ref="memory:2")
    assert_valid(rows)
    assert rows[0]["correlation_id"] != rows[1]["correlation_id"]


@pytest.mark.parametrize(
    "value",
    ["", "x" * 65, "has space", "line\nbreak", "AKIA" + "A" * 16, 7, b"0193"],
)
def test_record_replaces_an_invalid_correlation_id(places: Places, value: object) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    erase(journal, correlation_id=value)
    assert_valid(rows)
    assert rows[0]["correlation_id"] != value


def test_record_while_the_target_is_down_counts_nothing_delivered(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    places.unmount_target()
    entry = erase(journal, correlation_id=CID)
    assert len(rows) == 1
    assert rows[0]["detail"] == {"kind": "erase", "seq": entry.seq, "delivered": 0, "renumbered": 0}


def test_failed_record_writes_one_error_row(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    shutil.rmtree(places.local)
    with pytest.raises(JournalUnavailableError):
        erase(journal, correlation_id=CID)
    assert len(rows) == 1
    assert_valid(rows)
    row = rows[0]
    assert row["event"] == "erasure_journaled"
    assert row["result"] == "error"
    assert row["error_code"] == "PK-UPSTREAM-001"
    assert row["correlation_id"] == CID
    assert row["detail"] == {"kind": "erase", "delivered": 0, "renumbered": 0}
    assert_no_content(row)


def test_invalid_input_writes_no_row(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    with pytest.raises(ValueError):
        journal.record(Kind.ERASE, object_ref="has space", sub=ANNA, reason=REASON)
    assert rows == []


def test_a_failing_sink_fails_the_record_and_keeps_the_entry(places: Places) -> None:
    def broken(row: dict[str, object]) -> None:
        raise RuntimeError("outbox down")

    journal = ErasureJournal(
        "assist",
        key=KEY,
        target_dir=places.target,
        local_dir=places.local,
        audit=broken,
        writer="assist",
    )
    with pytest.raises(RuntimeError):
        erase(journal)
    # The deletion of the caller rolls back with its transaction; the entry
    # stays, as after any rolled-back deletion (README, caller contract).
    assert (places.target / "assist.jsonl").read_text(encoding="ascii").count("\n") == 1


# --- flush, delivery and renumbering ---------------------------------------------


def test_flush_writes_one_row_with_delivered_and_renumbered(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    places.unmount_target()
    erase(journal, object_ref="memory:1")
    erase(journal, object_ref="memory:2")
    places.mount_target()
    rows.clear()
    journal.flush(correlation_id=CID)
    assert len(rows) == 1
    assert_valid(rows)
    row = rows[0]
    assert row["event"] == "erasure_journal_flushed"
    assert row["result"] == "allowed"
    assert row["correlation_id"] == CID
    assert row["detail"] == {"delivered": 2, "renumbered": 0}
    journal.flush()
    assert len(rows) == 2
    assert rows[1]["detail"] == {"delivered": 0, "renumbered": 0}


def renumbered_journal(places: Places, rows: list[dict[str, object]]) -> ErasureJournal:
    """The local copy comes back from an older backup and hands out a taken seq."""
    journal = make_journal(places, rows)
    erase(journal, object_ref="memory:1")
    snapshot = places.snapshot_local()
    erase(journal, object_ref="memory:2")
    places.restore_local(snapshot)
    places.unmount_target()
    provisional = erase(journal, object_ref="memory:3")
    assert provisional.seq == 2
    places.mount_target()
    return journal


def test_flush_counts_a_renumbered_entry(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = renumbered_journal(places, rows)
    rows.clear()
    status = journal.flush(correlation_id=CID)
    assert status.renumbered_from == 2
    assert len(rows) == 1
    assert rows[0]["detail"] == {"delivered": 1, "renumbered": 1}
    assert_valid(rows)


def test_record_counts_the_backlog_it_delivers(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = renumbered_journal(places, rows)
    rows.clear()
    entry = erase(journal, object_ref="memory:4", correlation_id=CID)
    assert entry.seq == 4
    assert len(rows) == 1
    assert rows[0]["detail"] == {"kind": "erase", "seq": 4, "delivered": 2, "renumbered": 1}


def test_failed_flush_writes_one_error_row(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    shutil.rmtree(places.local)
    with pytest.raises(JournalUnavailableError):
        journal.flush(correlation_id=CID)
    assert len(rows) == 1
    assert_valid(rows)
    assert rows[0]["event"] == "erasure_journal_flushed"
    assert rows[0]["result"] == "error"
    assert rows[0]["error_code"] == "PK-UPSTREAM-001"
    assert rows[0]["detail"] == {"delivered": 0, "renumbered": 0}


def test_entries_audits_a_delivery_and_nothing_else(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    erase(journal)
    rows.clear()
    journal.entries(correlation_id=CID)
    assert rows == []  # a read that delivers nothing writes nothing
    places.unmount_target()
    erase(journal, object_ref="memory:2")
    places.mount_target()
    rows.clear()
    read = journal.entries(correlation_id=CID)
    assert len(read.entries) == 2
    assert len(rows) == 1
    assert rows[0]["event"] == "erasure_journal_flushed"
    assert rows[0]["detail"] == {"delivered": 1, "renumbered": 0}
    assert rows[0]["correlation_id"] == CID


def test_status_writes_no_row(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    places.unmount_target()
    erase(journal)
    places.mount_target()
    rows.clear()
    assert journal.status().target_pending == 1
    assert rows == []


def test_acknowledge_renumbering_writes_one_row(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = renumbered_journal(places, rows)
    journal.flush()
    rows.clear()
    journal.acknowledge_renumbering(correlation_id=CID)
    assert journal.status().renumbered_from is None
    assert len(rows) == 1
    assert_valid(rows)
    row = rows[0]
    assert row["event"] == "erasure_renumbering_acknowledged"
    assert row["result"] == "allowed"
    assert row["correlation_id"] == CID
    assert row["detail"] == {"renumbered_from": 2}
    journal.acknowledge_renumbering()
    assert len(rows) == 2
    assert rows[1]["detail"] is None  # nothing was set


def test_every_journal_row_is_content_free(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = renumbered_journal(places, rows)
    journal.flush()
    journal.acknowledge_renumbering()
    entries = journal.entries().entries
    assert_valid(rows)
    for row in rows:
        assert row["event"] in JOURNAL_EVENTS
        assert_no_content(row, *entries)


# --- construction ------------------------------------------------------------------


def test_journal_needs_a_sink_and_a_writer(places: Places) -> None:
    with pytest.raises(TypeError):
        ErasureJournal(  # type: ignore[call-arg]
            "assist", key=KEY, target_dir=places.target, local_dir=places.local
        )
    with pytest.raises(TypeError, match="audit"):
        ErasureJournal(
            "assist",
            key=KEY,
            target_dir=places.target,
            local_dir=places.local,
            audit="not callable",  # type: ignore[arg-type]
            writer="assist",
        )
    with pytest.raises(ValueError, match="writer"):
        ErasureJournal(
            "assist",
            key=KEY,
            target_dir=places.target,
            local_dir=places.local,
            audit=discard,
            writer="Not A Writer",
        )


def discard(row: dict[str, object]) -> None:
    """Audit sink that drops the rows."""


# --- the audit writer as the sink --------------------------------------------------


class NoIngest:
    def send(self, body: bytes) -> bytes:
        raise AssertionError("the test does not deliver")


@pytest.fixture
def outbox(tmp_path: Path) -> Iterator[FileAuditWriter]:
    yield FileAuditWriter(tmp_path / "audit" / "outbox.sqlite3", NoIngest())


def outbox_rows(writer: FileAuditWriter) -> list[dict[str, Any]]:
    with sqlite3.connect(writer.path) as conn:
        bodies = conn.execute("SELECT body FROM audit_outbox ORDER BY source_seq").fetchall()
    return [json.loads(body) for (body,) in bodies]


def test_audit_writer_outbox_holds_one_row_per_write(
    places: Places, outbox: FileAuditWriter
) -> None:
    journal = ErasureJournal(
        "assist",
        key=KEY,
        target_dir=places.target,
        local_dir=places.local,
        audit=outbox.record,
        writer="assist/erasure",
        clock=FixedClock(),
    )
    places.unmount_target()
    first = erase(journal, object_ref="memory:1", correlation_id=CID)
    places.mount_target()
    second = erase(journal, object_ref="memory:2", correlation_id=CID)
    journal.flush(correlation_id=CID)
    journal.acknowledge_renumbering(correlation_id=CID)

    stored = outbox_rows(outbox)
    assert [r["event"] for r in stored] == [
        "erasure_journaled",
        "erasure_journaled",
        "erasure_journal_flushed",
        "erasure_renumbering_acknowledged",
    ]
    assert [r["source_seq"] for r in stored] == [1, 2, 3, 4]
    assert stored[0]["detail"] == {"kind": "erase", "seq": 1, "delivered": 0, "renumbered": 0}
    assert stored[1]["detail"] == {"kind": "erase", "seq": 2, "delivered": 2, "renumbered": 0}
    for row in stored:
        validate_event(row)
        assert row["correlation_id"] == CID
        assert row["writer"] == "assist/erasure"
        assert_no_content(row, first, second)


# --- replay ------------------------------------------------------------------------


def test_replayed_event_carries_the_replay_result() -> None:
    result = ReplayResult(
        trigger=ReplayTrigger.RECOVER_SNAPSHOT,
        applied=3,
        last_seq=7,
        by_kind={"erase": 2, "delivery": 1},
        replayed_from=4,
        journal_end=7,
    )
    row = erasure_replayed_event(
        result, module="assist", writer="assist", correlation_id=CID, clock=FixedClock()
    )
    assert_valid([row])
    assert row["event"] == "erasure_replayed"
    assert row["result"] == "allowed"
    assert row["correlation_id"] == CID
    assert row["object_ref"] == {"type": "erasure_journal", "id": "assist"}
    assert row["identity_kind"] is None
    assert row["detail"] == {
        "count": 3,
        "seq": 7,
        "trigger": "recover-snapshot",
        "by_kind": {"erase": 2, "delivery": 1},
        "replayed_from": 4,
        "journal_end": 7,
        "journal_behind": False,
    }


def test_replayed_event_flags_a_journal_behind_the_module() -> None:
    result = ReplayResult(
        trigger=ReplayTrigger.RESTORE, applied=0, last_seq=9, replayed_from=9, journal_end=5
    )
    row = erasure_replayed_event(
        result,
        module="studio",
        writer="studio",
        correlation_id="not valid!",
        service_account="papaia-ctl",
    )
    assert_valid([row])
    detail = row["detail"]
    assert isinstance(detail, dict)
    assert detail["journal_behind"] is True
    assert detail["by_kind"] == {}
    assert detail["seq"] == 9
    assert row["correlation_id"] != "not valid!"
    assert row["identity_kind"] == "service"
    assert row["service_account"] == "papaia-ctl"


def test_replayed_event_from_a_real_replay_has_no_content(places: Places) -> None:
    rows: list[dict[str, object]] = []
    journal = make_journal(places, rows)
    entries = [erase(journal, object_ref=f"memory:{i}") for i in range(3)]
    entries.append(
        journal.record(Kind.DELIVERY, object_ref="reminder:9@2026-11-21", sub=ANNA, reason="due")
    )
    result = replay(
        journal.entries().entries,
        applied_seq=1,
        handler=lambda entry: None,
        trigger=ReplayTrigger.ROLLBACK,
    )
    row = erasure_replayed_event(result, module="assist", writer="assist", correlation_id=CID)
    assert_valid([row])
    assert row["detail"] == {
        "count": 3,
        "seq": 4,
        "trigger": "rollback",
        "by_kind": {"erase": 2, "delivery": 1},
        "replayed_from": 1,
        "journal_end": 4,
        "journal_behind": False,
    }
    assert_no_content(row, *entries)


def test_lifecycle_replay_row_carries_the_replay_result(places: Places, tmp_path: Path) -> None:
    journal_rows: list[dict[str, object]] = []
    journal = make_journal(places, journal_rows)
    erase(journal, object_ref="memory:1")
    erase(journal, object_ref="memory:2")
    applied = {"seq": 0}

    def apply(entry: JournalEntry) -> None:
        applied["seq"] = entry.seq

    handler_rows: list[dict[str, object]] = []
    gate = StartGate(journal, lambda: applied["seq"])
    handler = LifecycleHandler(
        journal=journal,
        gate=gate,
        applied_seq=lambda: applied["seq"],
        apply_entry=apply,
        audit=handler_rows.append,
        writer="assist",
    )
    response = handler.handle(
        b'{"action":"erasure-replay"}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 200
    assert len(handler_rows) == 1
    assert_valid(handler_rows)
    row = handler_rows[0]
    assert row["event"] == "erasure_replayed"
    assert row["service_account"] == "papaia-lifecycle"
    assert row["detail"] == {
        "count": 2,
        "seq": 2,
        "trigger": "lifecycle",
        "by_kind": {"erase": 2},
        "replayed_from": 0,
        "journal_end": 2,
        "journal_behind": False,
    }
    # the journal's own row of this request carries the request's correlation id
    assert [r["event"] for r in journal_rows[2:]] == ["erasure_renumbering_acknowledged"]
    assert journal_rows[2]["correlation_id"] == CID
