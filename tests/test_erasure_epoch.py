"""State epoch check at module start, journal kinds for revocations and the lifecycle helper."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from papaia_kit.audit import validate_event
from papaia_kit.audit.outbox import prepare_row
from papaia_kit.erasure import (
    EPOCH_FILE,
    EPOCH_SCHEMA,
    JOURNAL_SCHEMA,
    STATE_EPOCH_BEHIND_MESSAGE,
    Epoch,
    EpochState,
    ErasureJournal,
    ErasureKey,
    JournalCorruptError,
    JournalEntry,
    JournalUnavailableError,
    Kind,
    LifecycleAction,
    LifecycleHandler,
    LifecycleRequestError,
    ModuleNotReadyError,
    StartGate,
    check_state_epoch,
    kinds_for,
    parse_lifecycle_request,
    read_epoch,
    read_journal,
    write_epoch,
)
from tests.conftest import REPO_ROOT

KEY = ErasureKey(hashlib.sha256(b"test-installation-key").digest())


def discard(row: dict[str, object]) -> None:
    """Audit sink of tests that do not look at the rows (tests/test_erasure_audit.py does)."""


ANNA = "8f14e45f-ceea-467a-9a3c-2b1e7f6d4c10"
CID = "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b"


class FixedClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 20, 9, 30, 0, 123456, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


class Ticks:
    """Monotonic clock for the recheck interval."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class ModuleDb:
    """A module database that keeps its data and the applied erasure seq together."""

    def __init__(self, path: Path) -> None:
        self.conn = sqlite3.connect(path)
        self.conn.execute("CREATE TABLE IF NOT EXISTS memory (id TEXT PRIMARY KEY)")
        self.conn.execute("CREATE TABLE IF NOT EXISTS erasure_state (applied_seq INTEGER)")
        if self.conn.execute("SELECT COUNT(*) FROM erasure_state").fetchone()[0] == 0:
            self.conn.execute("INSERT INTO erasure_state VALUES (0)")
        self.conn.commit()

    def applied_seq(self) -> int:
        return int(self.conn.execute("SELECT applied_seq FROM erasure_state").fetchone()[0])

    def add(self, object_id: str) -> None:
        with self.conn:
            self.conn.execute("INSERT INTO memory VALUES (?)", (object_id,))

    def erase(self, journal: ErasureJournal, object_id: str) -> JournalEntry:
        with self.conn:
            entry = journal.record(Kind.ERASE, object_ref=object_id, sub=ANNA, reason="art17")
            self.conn.execute("DELETE FROM memory WHERE id = ?", (object_id,))
            self.conn.execute("UPDATE erasure_state SET applied_seq = ?", (entry.seq,))
        return entry

    def apply(self, entry: JournalEntry) -> None:
        with self.conn:
            if entry.kind is Kind.ERASE:
                self.conn.execute("DELETE FROM memory WHERE id = ?", (entry.object_ref,))
            self.conn.execute("UPDATE erasure_state SET applied_seq = ?", (entry.seq,))

    def ids(self) -> set[str]:
        return {row[0] for row in self.conn.execute("SELECT id FROM memory")}


class Dirs:
    def __init__(self, root: Path) -> None:
        self.target = root / "backup" / "erasure-journal"
        self.local = root / "papaia-erasure"
        self.mirror = root / "offsite" / "erasure-journal"
        for d in (self.target, self.local, self.mirror):
            d.mkdir(parents=True)


@pytest.fixture
def dirs(tmp_path: Path) -> Dirs:
    return Dirs(tmp_path)


def make_journal(dirs: Dirs, module: str = "assist", *, mirror: bool = False) -> ErasureJournal:
    return ErasureJournal(
        module,
        key=KEY,
        target_dir=dirs.target,
        local_dir=dirs.local,
        audit=discard,
        writer=module,
        mirror_dir=dirs.mirror if mirror else None,
        clock=FixedClock(),
    )


@pytest.fixture
def snapshot(tmp_path: Path) -> Iterator[tuple[ModuleDb, Path]]:
    """Module database file that can be copied like a VM snapshot."""
    path = tmp_path / "module.db"
    db = ModuleDb(path)
    yield db, path
    db.conn.close()


def restore_copy(src: Path, dst: Path) -> ModuleDb:
    shutil.copyfile(src, dst)
    return ModuleDb(dst)


# --- journal kinds -------------------------------------------------------------


def test_revoke_and_core_kinds_share_the_format() -> None:
    values = {k.value for k in Kind}
    assert {
        "erase",
        "erase_subject",
        "delivery",
        "revoke",
        "account_disable",
        "account_delete",
        "role_revoke",
        "session_revoke",
        "credential_reset",
        "key_revoke",
    } == values


def test_kinds_per_journal_source() -> None:
    assert Kind.REVOKE in kinds_for("flow")
    assert Kind.REVOKE in kinds_for("assist")
    assert Kind.SESSION_REVOKE not in kinds_for("flow")
    assert kinds_for("identity") == {
        Kind.ACCOUNT_DISABLE,
        Kind.ACCOUNT_DELETE,
        Kind.ROLE_REVOKE,
        Kind.SESSION_REVOKE,
        Kind.CREDENTIAL_RESET,
    }
    assert Kind.KEY_REVOKE in kinds_for("model-gateway")
    assert Kind.KEY_REVOKE not in kinds_for("core-chat")
    assert Kind.KEY_REVOKE not in kinds_for("assist")


def test_revoke_entry_written_by_the_holder(dirs: Dirs) -> None:
    journal = make_journal(dirs, "flow")
    entry = journal.record(Kind.REVOKE, object_ref="delegation:7f3a", sub=ANNA, reason="revoked")
    assert entry.kind is Kind.REVOKE
    assert read_journal("flow", [dirs.target]) == [entry]


def test_identity_kinds_written_by_the_core_source(dirs: Dirs) -> None:
    journal = make_journal(dirs, "identity")
    first = journal.record(
        Kind.SESSION_REVOKE, object_ref="session:all", sub=ANNA, reason="emergency_stop"
    )
    second = journal.record(
        Kind.CREDENTIAL_RESET, object_ref="credential:password", sub=ANNA, reason="reset"
    )
    assert (first.seq, second.seq) == (1, 2)
    gateway = make_journal(dirs, "model-gateway")
    revoked = gateway.record(Kind.KEY_REVOKE, object_ref="key:k-41", sub=ANNA, reason="rotation")
    assert "sk-" not in revoked.to_line()


@pytest.mark.parametrize(
    ("module", "kind"),
    [
        ("assist", Kind.SESSION_REVOKE),
        ("flow", Kind.KEY_REVOKE),
        ("identity", Kind.ERASE),
        ("core-chat", Kind.DELIVERY),
        ("model-gateway", Kind.REVOKE),
    ],
)
def test_kind_outside_its_source_is_refused(dirs: Dirs, module: str, kind: Kind) -> None:
    with pytest.raises(ValueError, match="kind"):
        make_journal(dirs, module).record(kind, object_ref="x:1", sub=ANNA, reason="test")


def test_reader_refuses_a_kind_foreign_to_the_module(dirs: Dirs) -> None:
    entry = make_journal(dirs, "assist").record(
        Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17"
    )
    line = json.loads(entry.to_line())
    line["kind"] = "account_delete"
    (dirs.target / "assist.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8")
    with pytest.raises(JournalCorruptError):
        read_journal("assist", [dirs.target])


def test_entry_schema_matches_the_kinds_per_source() -> None:
    schema = json.loads((REPO_ROOT / "schemas" / JOURNAL_SCHEMA).read_text(encoding="utf-8"))
    validator = Draft202012Validator(schema)
    assert schema["properties"]["kind"]["enum"] == [k.value for k in Kind]
    base = {
        "id": "3f2504e0-4f89-41d3-9a0c-0305e82c3301",
        "seq": 1,
        "object_ref": "x:1",
        "subject_ref": "a" * 64,
        "at": "2026-11-20T09:30:00.123Z",
        "reason": "test",
    }
    for module in ("assist", "flow", "identity", "core-chat", "model-gateway"):
        for kind in Kind:
            record = {**base, "module": module, "kind": kind.value}
            assert validator.is_valid(record) == (kind in kinds_for(module)), (module, kind)


# --- epoch file ----------------------------------------------------------------


def test_epoch_round_trip(dirs: Dirs) -> None:
    assert read_epoch(dirs.target) is None
    write_epoch(dirs.target, Epoch(generation=3, seq={"assist": 4, "identity": 2}))
    epoch = read_epoch(dirs.target)
    assert epoch is not None
    assert epoch == Epoch(generation=3, seq={"assist": 4, "identity": 2})
    assert epoch.seq_of("flow") == 0
    data = json.loads((dirs.target / EPOCH_FILE).read_text(encoding="utf-8"))
    assert data == {
        "format": "papaia.erasure-epoch/1",
        "generation": 3,
        "seq": {"assist": 4, "identity": 2},
    }
    assert stat_mode(dirs.target / EPOCH_FILE) & 0o007 == 0


def stat_mode(path: Path) -> int:
    return os.stat(path).st_mode


@pytest.mark.parametrize(
    "content",
    [
        b"not json",
        b'{"format":"papaia.erasure-epoch/1","generation":1,"seq":{}, "extra":1}',
        b'{"format":"papaia.erasure-epoch/2","generation":1,"seq":{}}',
        b'{"format":"papaia.erasure-epoch/1","generation":-1,"seq":{}}',
        b'{"format":"papaia.erasure-epoch/1","generation":true,"seq":{}}',
        b'{"format":"papaia.erasure-epoch/1","generation":1,"seq":{"Bad Name":1}}',
        b'{"format":"papaia.erasure-epoch/1","generation":1,"seq":{"assist":1.5}}',
        b'{"format":"papaia.erasure-epoch/1","generation":1,"generation":2,"seq":{}}',
        b"[]",
    ],
)
def test_epoch_reader_refuses_malformed_files(dirs: Dirs, content: bytes) -> None:
    (dirs.target / EPOCH_FILE).write_bytes(content)
    with pytest.raises(JournalCorruptError) as info:
        read_epoch(dirs.target)
    assert "Bad Name" not in str(info.value)


def test_epoch_reader_needs_the_target_directory(tmp_path: Path) -> None:
    with pytest.raises(JournalUnavailableError):
        read_epoch(tmp_path / "not-mounted")


def test_epoch_reader_does_not_follow_symlinks(dirs: Dirs, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere.json"
    elsewhere.write_text('{"format":"papaia.erasure-epoch/1","generation":1,"seq":{}}')
    (dirs.target / EPOCH_FILE).symlink_to(elsewhere)
    with pytest.raises(JournalUnavailableError):
        read_epoch(dirs.target)


def test_epoch_writer_validates_input(dirs: Dirs) -> None:
    with pytest.raises(ValueError, match="generation"):
        Epoch(generation=-1, seq={})
    with pytest.raises(ValueError, match="module"):
        Epoch(generation=0, seq={"Not A Module": 1})
    with pytest.raises(ValueError, match="seq"):
        Epoch(generation=0, seq={"assist": -1})


def test_epoch_schema_matches_the_reader(dirs: Dirs) -> None:
    schema = json.loads((REPO_ROOT / "schemas" / EPOCH_SCHEMA).read_text(encoding="utf-8"))
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {"format", "generation", "seq"}
    write_epoch(dirs.target, Epoch(generation=1, seq={"assist": 2}))
    Draft202012Validator(schema).validate(
        json.loads((dirs.target / EPOCH_FILE).read_text(encoding="utf-8"))
    )


# --- start check -----------------------------------------------------------------


def test_module_behind_the_journal_is_not_ready_and_starts_no_job(
    dirs: Dirs, snapshot: tuple[ModuleDb, Path], tmp_path: Path
) -> None:
    db, path = snapshot
    journal = make_journal(dirs)
    db.add("memory:1")
    db.add("memory:2")
    backup = tmp_path / "vm-backup.db"
    shutil.copyfile(path, backup)
    db.erase(journal, "memory:1")
    db.erase(journal, "memory:2")
    # VM snapshot comes back: module database from before both deletions
    db.conn.close()
    restored = restore_copy(backup, path)
    assert restored.ids() == {"memory:1", "memory:2"}

    gate = StartGate(journal, restored.applied_seq)
    check = gate.check()
    assert check.state is EpochState.BEHIND
    assert not check.ready
    assert check.doctor == "fail"
    assert check.applied_seq == 0
    assert check.journal_seq == 2
    assert check.message == STATE_EPOCH_BEHIND_MESSAGE
    assert STATE_EPOCH_BEHIND_MESSAGE == (
        "Datenstand älter als das Löschjournal (z. B. nach Rückspielen einer VM-Sicherung). "
        "Ausführen: papaia-ctl recover-snapshot"
    )
    assert gate.health() == "down"

    ran: list[str] = []
    if gate.background_allowed():
        ran.append("schedule")
    assert ran == []
    with pytest.raises(ModuleNotReadyError) as info:
        gate.require_ready()
    envelope = info.value.envelope(CID)
    assert envelope.status == 503
    assert envelope.code == "PK-UPSTREAM-001"


def test_module_after_replay_is_ready(dirs: Dirs, snapshot: tuple[ModuleDb, Path]) -> None:
    db, path = snapshot
    journal = make_journal(dirs)
    db.add("memory:1")
    backup = path.with_name("backup.db")
    shutil.copyfile(path, backup)
    db.erase(journal, "memory:1")
    db.conn.close()
    restored = restore_copy(backup, path)
    gate = StartGate(journal, restored.applied_seq)
    assert not gate.check().ready

    events: list[dict[str, object]] = []
    handler = LifecycleHandler(
        journal=journal,
        gate=gate,
        applied_seq=restored.applied_seq,
        apply_entry=restored.apply,
        audit=events.append,
        writer="assist",
    )
    response = handler.handle(
        b'{"action":"erasure-replay"}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 200
    assert response.body["applied"] == 1
    assert response.body["applied_seq"] == 1
    assert response.body["ready"] is True
    assert restored.ids() == set()
    assert gate.ready
    assert gate.background_allowed()
    assert gate.health() == "ok"
    gate.require_ready()
    restored.conn.close()


def test_module_level_with_the_journal_is_ready(
    dirs: Dirs, snapshot: tuple[ModuleDb, Path]
) -> None:
    db, _ = snapshot
    journal = make_journal(dirs)
    db.add("memory:1")
    db.erase(journal, "memory:1")
    check = check_state_epoch(journal, db.applied_seq())
    assert check.state is EpochState.CURRENT
    assert check.ready
    assert check.doctor == "pass"
    assert check.recheck_after is None
    assert check.audit_event is None


def test_fresh_module_without_entries_is_ready(dirs: Dirs) -> None:
    check = check_state_epoch(make_journal(dirs), 0)
    assert check.state is EpochState.CURRENT
    assert check.journal_seq == 0


def test_epoch_ahead_of_the_module_counts_as_behind(dirs: Dirs) -> None:
    write_epoch(dirs.target, Epoch(generation=4, seq={"assist": 3}))
    check = check_state_epoch(make_journal(dirs), 0)
    assert check.state is EpochState.BEHIND
    assert check.journal_seq == 3
    assert check.generation == 4


def test_generation_is_reported(dirs: Dirs) -> None:
    write_epoch(dirs.target, Epoch(generation=7, seq={}))
    check = check_state_epoch(make_journal(dirs), 0)
    assert check.state is EpochState.CURRENT
    assert check.generation == 7


def test_unreachable_target_gives_a_provisional_check_with_warn(dirs: Dirs) -> None:
    journal = make_journal(dirs)
    entry = journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    shutil.rmtree(dirs.target)  # target unmounted
    check = check_state_epoch(journal, entry.seq)
    assert check.state is EpochState.UNVERIFIED
    assert check.ready
    assert check.doctor == "warn"
    assert check.recheck_after == 15 * 60
    assert check.audit_event == "state_epoch_unverified"
    assert check.message is not None
    assert "erasure_journal" in check.message
    assert check.checked_against == ("local copy",)


def test_unreachable_target_with_backlog_in_the_local_buffer_is_behind(dirs: Dirs) -> None:
    journal = make_journal(dirs)
    journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    shutil.rmtree(dirs.target)
    check = check_state_epoch(journal, 0)
    assert check.state is EpochState.BEHIND
    assert not check.ready
    assert check.doctor == "fail"


def test_unreachable_target_checks_the_mirror_too(dirs: Dirs) -> None:
    writer = make_journal(dirs, mirror=True)
    writer.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    # the local copy was lost together with the VM; the target is down
    shutil.rmtree(dirs.local)
    dirs.local.mkdir()
    shutil.rmtree(dirs.target)
    check = check_state_epoch(make_journal(dirs, mirror=True), 0)
    assert check.state is EpochState.BEHIND
    assert "mirror" in check.checked_against


def test_unknown_state_is_never_ready(dirs: Dirs) -> None:
    journal = make_journal(dirs)
    shutil.rmtree(dirs.target)
    shutil.rmtree(dirs.local)
    check = check_state_epoch(journal, 0)
    assert check.state is EpochState.UNKNOWN
    assert not check.ready
    assert check.doctor == "fail"
    assert check.recheck_after == 60
    assert check.audit_event == "state_epoch_unknown"


def test_gate_audits_unknown_apart_from_unverified(dirs: Dirs) -> None:
    events: list[dict[str, object]] = []
    journal = make_journal(dirs)
    hidden = dirs.target.with_name("hidden")
    dirs.target.rename(hidden)

    def broken() -> int:
        raise sqlite3.OperationalError("database is locked")

    StartGate(journal, broken, audit=events.append, writer="assist").check()
    StartGate(journal, lambda: 0, audit=events.append, writer="assist").check()
    assert [(e["event"], e["result"]) for e in events] == [
        ("state_epoch_unknown", "denied"),
        ("state_epoch_unverified", "allowed"),
    ]
    for event in events:
        validate_event({**event, "source_seq": 1})


def test_corrupt_epoch_is_only_a_provisional_check(dirs: Dirs) -> None:
    (dirs.target / EPOCH_FILE).write_text("{", encoding="utf-8")
    check = check_state_epoch(make_journal(dirs), 0)
    assert check.state is EpochState.UNVERIFIED
    assert check.doctor == "warn"
    assert any("epoch" in p for p in check.problems)


def test_corrupt_target_journal_is_only_a_provisional_check(dirs: Dirs) -> None:
    journal = make_journal(dirs)
    entry = journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    with (dirs.target / "assist.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("garbage\n")
    check = check_state_epoch(journal, entry.seq)
    assert check.state is EpochState.UNVERIFIED


def test_damaged_target_with_entries_beyond_the_applied_seq_is_behind(dirs: Dirs) -> None:
    journal = make_journal(dirs)
    journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    journal.record(Kind.ERASE, object_ref="memory:2", sub=ANNA, reason="art17")
    # the VM backup brings back the module database and the local copy at seq 0
    shutil.rmtree(dirs.local)
    dirs.local.mkdir()
    with (dirs.target / "assist.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("garbage\n")
    assert not (dirs.target / EPOCH_FILE).exists()
    check = check_state_epoch(journal, 0)
    assert check.state is EpochState.BEHIND
    assert not check.ready
    assert check.journal_seq == 2
    assert check.backlog == 2
    assert check.doctor == "fail"


def test_conflicting_target_with_a_higher_seq_is_behind(dirs: Dirs, tmp_path: Path) -> None:
    journal = make_journal(dirs)
    journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    journal.record(Kind.ERASE, object_ref="memory:2", sub=ANNA, reason="art17")
    saved = tmp_path / "local-at-seq-2"
    shutil.copytree(dirs.local, saved)
    journal.record(Kind.ERASE, object_ref="memory:3", sub=ANNA, reason="art17")
    shutil.rmtree(dirs.local)
    shutil.copytree(saved, dirs.local)
    # the final line of seq 1 changed at the target: the target is a conflict
    path = dirs.target / "assist.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    first = json.loads(lines[0])
    first["object_ref"] = "memory:99"
    lines[0] = json.dumps(first, separators=(",", ":")) + "\n"
    path.write_text("".join(lines), encoding="utf-8")
    check = check_state_epoch(journal, 2)
    assert any("target" in p for p in check.problems)
    assert check.state is EpochState.BEHIND
    assert not check.ready
    assert check.journal_seq == 3


def test_conflicting_target_without_a_backlog_is_not_current(dirs: Dirs, tmp_path: Path) -> None:
    journal = make_journal(dirs)
    journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    path = dirs.target / "assist.jsonl"
    first = json.loads(path.read_text(encoding="utf-8"))
    first["object_ref"] = "memory:99"
    path.write_text(json.dumps(first, separators=(",", ":")) + "\n", encoding="utf-8")
    check = check_state_epoch(journal, 1)
    assert check.state is EpochState.UNVERIFIED
    assert "target" not in check.checked_against


def test_renumbered_entry_counts_as_behind(dirs: Dirs) -> None:
    journal = make_journal(dirs)
    (dirs.local / ".assist.renumbered").write_text("1\n", encoding="ascii")
    journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    check = check_state_epoch(journal, 1)
    assert check.state is EpochState.BEHIND


def test_journal_shorter_than_the_module_state_warns(dirs: Dirs) -> None:
    check = check_state_epoch(make_journal(dirs), 5)
    assert check.ready
    assert check.journal_behind
    assert check.doctor == "warn"


@pytest.mark.parametrize("applied", [-1, True, 1.0, "1", 2**53])
def test_applied_seq_is_checked(dirs: Dirs, applied: object) -> None:
    with pytest.raises((TypeError, ValueError)):
        check_state_epoch(make_journal(dirs), applied)  # type: ignore[arg-type]


def test_gate_fails_closed_when_the_module_database_is_unavailable(dirs: Dirs) -> None:
    def broken() -> int:
        raise sqlite3.OperationalError("database is locked")

    gate = StartGate(make_journal(dirs), broken)
    check = gate.check()
    assert check.state is EpochState.UNKNOWN
    assert not gate.ready
    assert "database is locked" not in " ".join(check.problems)


def test_gate_is_not_ready_before_the_first_check(dirs: Dirs) -> None:
    gate = StartGate(make_journal(dirs), lambda: 0)
    assert gate.last is None
    assert not gate.ready
    assert not gate.background_allowed()
    assert gate.health() == "down"
    with pytest.raises(ModuleNotReadyError):
        gate.require_ready()


def test_recheck_turns_a_provisional_ready_into_not_ready(dirs: Dirs) -> None:
    journal = make_journal(dirs)
    hidden = dirs.target.with_name("hidden")
    dirs.target.rename(hidden)
    ticks = Ticks()
    gate = StartGate(journal, lambda: 0, monotonic=ticks)
    assert gate.check().state is EpochState.UNVERIFIED
    assert gate.ready
    assert gate.health() == "degraded"
    assert gate.check_if_due() is None  # not due yet
    # another module journaled a deletion meanwhile? no: this module's own target
    hidden.rename(dirs.target)
    write_epoch(dirs.target, Epoch(generation=1, seq={"assist": 1}))
    ticks.now += 15 * 60
    check = gate.check_if_due()
    assert check is not None
    assert check.state is EpochState.BEHIND
    assert not gate.ready


def test_gate_writes_an_audit_event_on_each_change_of_state(dirs: Dirs) -> None:
    events: list[dict[str, object]] = []
    journal = make_journal(dirs)
    journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    gate = StartGate(journal, lambda: 0, audit=events.append, writer="assist")
    gate.check()
    gate.check()
    assert [e["event"] for e in events] == ["state_epoch_behind"]
    for event in events:
        validate_event({**event, "source_seq": 1})
        assert event["detail"] == {"count": 1}
        assert "subject_ref" not in json.dumps(event)


# --- lifecycle request ----------------------------------------------------------


def test_parse_lifecycle_request() -> None:
    assert parse_lifecycle_request(b'{"action":"erasure-replay"}') is LifecycleAction.ERASURE_REPLAY
    assert parse_lifecycle_request({"action": "post-restore"}) is LifecycleAction.POST_RESTORE


@pytest.mark.parametrize(
    "body",
    [
        b"",
        b"not json",
        b"[]",
        b'{"action":"drop-tables"}',
        b'{"action":"erasure-replay","since":0}',
        b'{"action":"erasure-replay","action":"post-restore"}',
        b'{"action":1}',
        b"{}",
        b'{"action":"erasure-replay"' + b" " * 2048 + b"}",
        '{"action":"erasure-replay"}'.encode("utf-16"),
    ],
)
def test_parse_lifecycle_request_rejects_bad_bodies(body: bytes) -> None:
    with pytest.raises(LifecycleRequestError):
        parse_lifecycle_request(body)


class Setup:
    def __init__(self, dirs: Dirs, tmp_path: Path) -> None:
        self.journal = make_journal(dirs)
        self.db = ModuleDb(tmp_path / "m.db")
        self.events: list[dict[str, object]] = []
        self.post_restore_calls = 0
        self.gate = StartGate(self.journal, self.db.applied_seq)
        self.handler = LifecycleHandler(
            journal=self.journal,
            gate=self.gate,
            applied_seq=self.db.applied_seq,
            apply_entry=self.db.apply,
            post_restore=self.post_restore,
            audit=self.events.append,
            writer="assist",
        )

    def post_restore(self) -> Mapping[str, int]:
        self.post_restore_calls += 1
        return {"delegations": 2, "offline_sessions": 1}


@pytest.fixture
def setup(dirs: Dirs, tmp_path: Path) -> Iterator[Setup]:
    s = Setup(dirs, tmp_path)
    yield s
    s.db.conn.close()


def assert_events_valid(events: list[dict[str, object]]) -> None:
    for event in events:
        assert "source_seq" not in event
        validate_event({**event, "source_seq": 1})
        prepare_row(event, 1)  # what AuditWriter.write runs before the outbox insert
        assert event["correlation_id"] == CID


def test_lifecycle_rejects_other_callers(setup: Setup) -> None:
    setup.journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    response = setup.handler.handle(
        b'{"action":"erasure-replay"}', caller="flow-engine", correlation_id=CID
    )
    assert response.status == 403
    assert response.body["code"] == "PK-ACCESS-001"
    assert setup.db.applied_seq() == 0
    assert [(e["event"], e["result"]) for e in setup.events] == [
        ("lifecycle_request_rejected", "denied")
    ]
    assert_events_valid(setup.events)


@pytest.mark.parametrize("caller", [None, ""])
def test_lifecycle_rejects_missing_caller(setup: Setup, caller: str | None) -> None:
    response = setup.handler.handle(
        b'{"action":"erasure-replay"}', caller=caller, correlation_id=CID
    )
    assert response.status == 403
    assert_events_valid(setup.events)


def test_lifecycle_rejects_invalid_body(setup: Setup) -> None:
    response = setup.handler.handle(
        b'{"action":"erasure-replay","x":1}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 400
    assert response.body["code"] == "PK-INPUT-001"
    assert setup.events[0]["event"] == "lifecycle_request_rejected"
    assert_events_valid(setup.events)


def test_lifecycle_erasure_replay_reports_counts_only(setup: Setup) -> None:
    setup.db.add("memory:1")
    setup.journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    setup.journal.record(Kind.DELIVERY, object_ref="reminder:9", sub=ANNA, reason="delivered")
    assert not setup.gate.check().ready
    response = setup.handler.handle(
        b'{"action":"erasure-replay"}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 200
    assert response.body == {
        "action": "erasure-replay",
        "module": "assist",
        "applied": 2,
        "applied_seq": 2,
        "by_kind": {"erase": 1, "delivery": 1},
        "provisional": False,
        "journal_behind": False,
        "state": "current",
        "ready": True,
    }
    assert setup.db.ids() == set()
    assert [(e["event"], e["result"]) for e in setup.events] == [("erasure_replayed", "allowed")]
    assert setup.events[0]["detail"] == {
        "count": 2,
        "seq": 2,
        "trigger": "lifecycle",
        "by_kind": {"erase": 1, "delivery": 1},
        "replayed_from": 0,
        "journal_end": 2,
        "journal_behind": False,
    }
    assert_events_valid(setup.events)
    text = json.dumps(response.body) + json.dumps(setup.events)
    assert KEY.subject_ref(ANNA) not in text
    assert "memory:1" not in text


def test_lifecycle_replay_clears_the_renumbering_marker(setup: Setup, dirs: Dirs) -> None:
    setup.journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    (dirs.local / ".assist.renumbered").write_text("1\n", encoding="ascii")
    assert setup.gate.check().state is EpochState.BEHIND
    response = setup.handler.handle(
        b'{"action":"erasure-replay"}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.body["ready"] is True
    assert not (dirs.local / ".assist.renumbered").exists()


def test_lifecycle_post_restore(setup: Setup) -> None:
    response = setup.handler.handle(
        b'{"action":"post-restore"}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 200
    assert response.body["counts"] == {"delegations": 2, "offline_sessions": 1}
    assert setup.post_restore_calls == 1
    assert setup.events[0]["event"] == "post_restore_applied"
    assert setup.events[0]["detail"] == {"count": 3}
    assert_events_valid(setup.events)


def test_lifecycle_post_restore_without_a_hook_is_a_no_op(dirs: Dirs, tmp_path: Path) -> None:
    journal = make_journal(dirs)
    db = ModuleDb(tmp_path / "x.db")
    events: list[dict[str, object]] = []
    handler = LifecycleHandler(
        journal=journal,
        gate=StartGate(journal, db.applied_seq),
        applied_seq=db.applied_seq,
        apply_entry=db.apply,
        audit=events.append,
        writer="data",
    )
    response = handler.handle(
        {"action": "post-restore"}, caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 200
    assert response.body["counts"] == {}
    db.conn.close()


def test_lifecycle_corrupt_journal_is_a_conflict(setup: Setup, dirs: Dirs) -> None:
    setup.journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    with (dirs.target / "assist.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("garbage\n")
    response = setup.handler.handle(
        b'{"action":"erasure-replay"}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 409
    assert response.body["code"] == "PK-CONFLICT-001"
    assert not setup.gate.ready
    assert setup.events[0]["result"] == "error"
    assert_events_valid(setup.events)


def test_lifecycle_failing_handler_is_an_error(dirs: Dirs, tmp_path: Path) -> None:
    journal = make_journal(dirs)
    journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    db = ModuleDb(tmp_path / "y.db")
    events: list[dict[str, object]] = []

    def failing(entry: JournalEntry) -> None:
        raise RuntimeError("secret detail " + entry.subject_ref)

    gate = StartGate(journal, db.applied_seq)
    handler = LifecycleHandler(
        journal=journal,
        gate=gate,
        applied_seq=db.applied_seq,
        apply_entry=failing,
        audit=events.append,
        writer="assist",
    )
    response = handler.handle(
        b'{"action":"erasure-replay"}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 500
    assert response.body["code"] == "PK-INTERNAL-001"
    assert "secret detail" not in json.dumps(response.body)
    assert not gate.ready
    assert events[0]["result"] == "error"
    assert_events_valid(events)
    db.conn.close()


def test_lifecycle_failing_acknowledgement_is_an_error(
    setup: Setup, dirs: Dirs, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup.db.add("memory:1")
    setup.journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    (dirs.local / ".assist.renumbered").write_text("1\n", encoding="ascii")

    def unwritable(*, correlation_id: object = None) -> None:
        raise JournalUnavailableError("local copy: Permission denied")

    monkeypatch.setattr(setup.journal, "acknowledge_renumbering", unwritable)
    response = setup.handler.handle(
        b'{"action":"erasure-replay"}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 503
    assert response.body["code"] == "PK-UPSTREAM-001"
    assert setup.db.ids() == set()  # the deletion was applied before the failure
    assert [(e["event"], e["result"]) for e in setup.events] == [("erasure_replayed", "error")]
    assert setup.events[0]["error_code"] == "PK-UPSTREAM-001"
    assert setup.events[0]["detail"] == {"count": 1}
    assert_events_valid(setup.events)


def test_lifecycle_failing_gate_check_after_replay_is_an_error(
    setup: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup.journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")

    def failing() -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(setup.gate, "check", failing)
    response = setup.handler.handle(
        b'{"action":"erasure-replay"}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 500
    assert response.body["code"] == "PK-INTERNAL-001"
    assert setup.db.applied_seq() == 1
    assert [(e["event"], e["result"]) for e in setup.events] == [("erasure_replayed", "error")]
    assert setup.events[0]["error_code"] == "PK-INTERNAL-001"
    assert_events_valid(setup.events)


def test_lifecycle_replay_with_target_down_is_provisional(setup: Setup, dirs: Dirs) -> None:
    setup.journal.record(Kind.ERASE, object_ref="memory:1", sub=ANNA, reason="art17")
    shutil.rmtree(dirs.target)
    response = setup.handler.handle(
        b'{"action":"erasure-replay"}', caller="papaia-lifecycle", correlation_id=CID
    )
    assert response.status == 200
    assert response.body["provisional"] is True
    assert response.body["state"] == "unverified"
    assert response.body["ready"] is True


def test_lifecycle_replaces_an_invalid_correlation_id(setup: Setup) -> None:
    response = setup.handler.handle(
        b'{"action":"post-restore"}', caller="papaia-lifecycle", correlation_id="bad id!"
    )
    assert response.status == 200
    assert setup.events[0]["correlation_id"] != "bad id!"


def test_lifecycle_handler_checks_its_configuration(setup: Setup) -> None:
    with pytest.raises(ValueError, match="writer"):
        LifecycleHandler(
            journal=setup.journal,
            gate=setup.gate,
            applied_seq=setup.db.applied_seq,
            apply_entry=setup.db.apply,
            audit=setup.events.append,
            writer="Not A Writer",
        )
    with pytest.raises(ValueError, match="caller"):
        LifecycleHandler(
            journal=setup.journal,
            gate=setup.gate,
            applied_seq=setup.db.applied_seq,
            apply_entry=setup.db.apply,
            audit=setup.events.append,
            writer="assist",
            allowed_callers=(),
        )
