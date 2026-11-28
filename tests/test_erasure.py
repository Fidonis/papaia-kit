"""Erasure journal: writer, reader, subject references and replay after restore."""

from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import random
import re
import stat
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from papaia_kit.erasure import (
    JOURNAL_SCHEMA,
    ErasureJournal,
    ErasureKey,
    JournalConflictError,
    JournalCorruptError,
    JournalEntry,
    JournalGapError,
    JournalUnavailableError,
    Kind,
    PlaceState,
    ReplayError,
    ReplayTrigger,
    read_journal,
    replay,
)
from papaia_kit.erasure import _journal as erasure_journal
from tests.conftest import REPO_ROOT

# Test keys are derived from a label so that no key material sits in the tree.
KEY = ErasureKey(hashlib.sha256(b"test-installation-key").digest())
OTHER_KEY = ErasureKey(hashlib.sha256(b"another-installation-key").digest())


def discard(row: dict[str, object]) -> None:
    """Audit sink of tests that do not look at the rows (tests/test_erasure_audit.py does)."""


ANNA = "8f14e45f-ceea-467a-9a3c-2b1e7f6d4c10"
BERND = "c9f0f895-fb98-4ab1-8c1d-3a5b2e6d7f21"


class FixedClock:
    def __init__(self) -> None:
        self.now = datetime(2026, 11, 20, 9, 30, 0, 123456, tzinfo=UTC)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


@dataclass
class Dirs:
    target: Path
    local: Path
    mirror: Path


@pytest.fixture
def dirs(tmp_path: Path) -> Dirs:
    target = tmp_path / "backup" / "erasure-journal"
    local = tmp_path / "papaia-erasure"
    mirror = tmp_path / "offsite" / "erasure-journal"
    for d in (target, local, mirror):
        d.mkdir(parents=True)
    return Dirs(target, local, mirror)


def journal(dirs: Dirs, module: str = "assist", *, mirror: bool = False) -> ErasureJournal:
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


def lines(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# --- subject reference -------------------------------------------------------


def test_subject_ref_is_hmac_sha256_hex() -> None:
    ref = KEY.subject_ref(ANNA)
    assert re.fullmatch(r"[0-9a-f]{64}", ref)
    assert ref == KEY.subject_ref(ANNA)
    assert ref != KEY.subject_ref(BERND)


def test_subject_ref_is_not_reversible_without_the_key() -> None:
    ref = KEY.subject_ref(ANNA)
    assert ANNA not in ref
    # neither a plain hash of the subject nor the reference under another key
    assert ref != hashlib.sha256(ANNA.encode()).hexdigest()
    assert ref != OTHER_KEY.subject_ref(ANNA)
    # guessing over known subjects only succeeds with the installation key
    candidates = [ANNA, BERND, "admin", ""]
    assert [c for c in candidates if c and OTHER_KEY.matches(c, ref)] == []
    assert [c for c in candidates if c and KEY.matches(c, ref)] == [ANNA]


def test_matches_rejects_malformed_reference() -> None:
    assert not KEY.matches(ANNA, "not-a-reference")
    assert not KEY.matches(ANNA, KEY.subject_ref(ANNA).upper())


@pytest.mark.parametrize("sub", ["", "x" * 256, "line\nbreak", "tab\there", 42])
def test_subject_ref_rejects_invalid_subject(sub: object) -> None:
    with pytest.raises(ValueError, match="subject"):
        KEY.subject_ref(sub)  # type: ignore[arg-type]


def test_key_requires_32_bytes_and_hides_its_value(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        ErasureKey(b"short")
    with pytest.raises(TypeError):
        ErasureKey("a" * 64)  # type: ignore[arg-type]
    raw = hashlib.sha256(b"label").digest()
    key = ErasureKey(raw)
    assert raw.hex() not in repr(key)
    assert raw.hex() not in str(key)
    assert "redacted" in repr(key)


def test_key_file_holds_hex_text(tmp_path: Path) -> None:
    secret = tmp_path / "erasure-hmac"
    material = hashlib.sha256(b"file-label").hexdigest()
    for ending in ("", "\n", "\r\n"):
        secret.write_text(material + ending, encoding="ascii", newline="")
        key = ErasureKey.from_file(secret)
        assert key.subject_ref(ANNA) == ErasureKey(bytes.fromhex(material)).subject_ref(ANNA)
    secret.write_text(material.upper() + "\n", encoding="ascii")
    assert ErasureKey.from_file(secret).subject_ref(ANNA) == key.subject_ref(ANNA)


@pytest.mark.parametrize(
    "content",
    [
        b"\n",
        hashlib.sha256(b"short").hexdigest()[:62].encode() + b"\n",  # 31 bytes
        hashlib.sha256(b"x").hexdigest().encode() + b"\n\n",
        hashlib.sha256(b"x").hexdigest().encode() + b" ",
        b" " + hashlib.sha256(b"x").hexdigest().encode(),
        hashlib.sha256(b"x").hexdigest().encode()[:-1] + b"g",
        hashlib.sha256(b"x").hexdigest().encode()[:-1],  # odd number of digits
    ],
)
def test_key_file_rejects_anything_but_hex_text(tmp_path: Path, content: bytes) -> None:
    secret = tmp_path / "erasure-hmac"
    secret.write_bytes(content)
    with pytest.raises(ValueError, match="hex"):
        ErasureKey.from_file(secret)


def test_binary_key_file_is_not_silently_shortened(tmp_path: Path) -> None:
    # Raw key material that happens to end in a line feed must not be cut and
    # read as a shorter key that other components would not compute.
    secret = tmp_path / "erasure-hmac"
    secret.write_bytes(hashlib.sha256(b"binary").digest()[:31] + b"\n")
    with pytest.raises(ValueError, match="hex"):
        ErasureKey.from_file(secret)


# --- writing -----------------------------------------------------------------


def test_record_writes_one_line_to_target_and_local_copy(dirs: Dirs) -> None:
    j = journal(dirs)
    entry = j.record(Kind.ERASE, object_ref="memory:41", sub=ANNA, reason="user_request")

    assert entry.seq == 1
    assert entry.module == "assist"
    assert entry.kind is Kind.ERASE
    assert entry.subject_ref == KEY.subject_ref(ANNA)
    assert entry.at == "2026-11-20T09:30:01.123Z"
    assert re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", entry.id
    )

    target_file = dirs.target / "assist.jsonl"
    local_file = dirs.local / "assist.jsonl"
    assert target_file.read_bytes() == local_file.read_bytes()
    assert lines(target_file) == [
        {
            "id": entry.id,
            "module": "assist",
            "seq": 1,
            "kind": "erase",
            "object_ref": "memory:41",
            "subject_ref": KEY.subject_ref(ANNA),
            "at": "2026-11-20T09:30:01.123Z",
            "reason": "user_request",
        }
    ]


def test_journal_holds_neither_subject_nor_key(dirs: Dirs) -> None:
    j = journal(dirs)
    j.record(Kind.ERASE_SUBJECT, object_ref="person", sub=ANNA, reason="art17")
    text = (dirs.target / "assist.jsonl").read_text(encoding="utf-8")
    assert ANNA not in text
    assert hashlib.sha256(b"test-installation-key").hexdigest() not in text
    assert "subject_sub" not in text


def test_seq_is_gap_free_per_module(dirs: Dirs) -> None:
    a = journal(dirs, "assist")
    f = journal(dirs, "flow")
    assert [
        a.record(Kind.ERASE, object_ref=f"m:{i}", sub=ANNA, reason="r").seq for i in range(3)
    ] == [
        1,
        2,
        3,
    ]
    assert f.record(Kind.ERASE, object_ref="run:1", sub=ANNA, reason="r").seq == 1
    # a new writer instance continues from the files, not from memory
    assert (
        journal(dirs, "assist").record(Kind.ERASE, object_ref="m:9", sub=ANNA, reason="r").seq == 4
    )


def test_delivery_entry_names_reminder_and_due_time(dirs: Dirs) -> None:
    entry = journal(dirs).record(
        Kind.DELIVERY,
        object_ref="reminder:7@2026-11-21T08:00:00Z",
        sub=ANNA,
        reason="delivered",
    )
    assert entry.kind is Kind.DELIVERY
    assert lines(dirs.target / "assist.jsonl")[0]["kind"] == "delivery"


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"kind": "delete"}, "kind"),
        ({"kind": "session_revoke"}, "kind"),  # a core kind, foreign to a module journal
        ({"object_ref": ""}, "object_ref"),
        ({"object_ref": "memory 41"}, "object_ref"),
        ({"object_ref": "note:Anna hat Geburtstag"}, "object_ref"),
        ({"object_ref": "m:" + "1" * 300}, "object_ref"),
        ({"object_ref": "../m"}, "object_ref"),
        ({"reason": ""}, "reason"),
        ({"reason": "Person asked to forget the note about her illness"}, "reason"),
        ({"reason": "x" * 65}, "reason"),
        ({"sub": ""}, "subject"),
    ],
)
def test_record_rejects_invalid_input(dirs: Dirs, kwargs: dict[str, object], message: str) -> None:
    args: dict[str, object] = {
        "kind": Kind.ERASE,
        "object_ref": "memory:1",
        "sub": ANNA,
        "reason": "user_request",
    }
    args.update(kwargs)
    j = journal(dirs)
    with pytest.raises((ValueError, TypeError), match=message):
        j.record(**args)  # type: ignore[arg-type]
    assert not (dirs.target / "assist.jsonl").exists()
    assert not (dirs.local / "assist.jsonl").exists()


@pytest.mark.parametrize("module", ["", "Assist", "a/b", "..", "assist.jsonl", "x" * 41, "-x"])
def test_module_name_is_validated(dirs: Dirs, module: str) -> None:
    with pytest.raises(ValueError, match="module"):
        ErasureJournal(
            module,
            key=KEY,
            target_dir=dirs.target,
            local_dir=dirs.local,
            audit=discard,
            writer="assist",
        )


def test_naive_clock_is_rejected(dirs: Dirs) -> None:
    j = ErasureJournal(
        "assist",
        key=KEY,
        target_dir=dirs.target,
        local_dir=dirs.local,
        audit=discard,
        writer="assist",
        clock=lambda: datetime(2026, 11, 20, 9, 0),  # naive on purpose
    )
    with pytest.raises(ValueError, match="timezone"):
        j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")


def test_clock_in_other_zone_is_written_as_utc(dirs: Dirs) -> None:
    cet = timezone(timedelta(hours=1))
    j = ErasureJournal(
        "assist",
        key=KEY,
        target_dir=dirs.target,
        local_dir=dirs.local,
        audit=discard,
        writer="assist",
        clock=lambda: datetime(2026, 11, 20, 10, 0, 0, tzinfo=cet),
    )
    assert (
        j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r").at
        == "2026-11-20T09:00:00.000Z"
    )


def test_missing_local_copy_refuses_to_record(dirs: Dirs) -> None:
    dirs.local.rmdir()
    with pytest.raises(JournalUnavailableError):
        journal(dirs).record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    assert not (dirs.target / "assist.jsonl").exists()


# --- target unreachable, buffer and mirror -----------------------------------


def test_unreachable_target_buffers_locally_until_flush(dirs: Dirs) -> None:
    dirs.target.rmdir()
    j = journal(dirs)
    first = j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    second = j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")

    assert (first.seq, second.seq) == (1, 2)
    # the writer never creates the target: a missing mount must stay visible
    assert not dirs.target.exists()
    status = j.status()
    assert not status.target_reachable
    assert status.target_pending == 2
    assert not status.ok

    dirs.target.mkdir()
    status = j.flush()
    assert status.ok
    assert status.target_pending == 0
    assert [e["seq"] for e in lines(dirs.target / "assist.jsonl")] == [1, 2]
    assert (dirs.target / "assist.jsonl").read_bytes() == (dirs.local / "assist.jsonl").read_bytes()


def test_failed_target_write_keeps_entry_pending(dirs: Dirs) -> None:
    if os.geteuid() == 0:
        pytest.skip("permission bits do not bind the superuser")
    dirs.target.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        j = journal(dirs)
        entry = j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
        assert entry.seq == 1
        assert j.status().target_pending == 1
    finally:
        dirs.target.chmod(stat.S_IRWXU)
    j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")
    assert [e["seq"] for e in lines(dirs.target / "assist.jsonl")] == [1, 2]
    assert j.status().ok


def test_symlinked_journal_file_is_not_followed(dirs: Dirs, tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("keep\n", encoding="utf-8")
    (dirs.target / "assist.jsonl").symlink_to(outside)
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    assert outside.read_text(encoding="utf-8") == "keep\n"
    assert j.status().target_pending == 1


def test_mirror_receives_every_entry(dirs: Dirs) -> None:
    j = journal(dirs, mirror=True)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    assert (dirs.mirror / "assist.jsonl").read_bytes() == (
        dirs.target / "assist.jsonl"
    ).read_bytes()
    assert j.status().ok


def test_unreachable_mirror_is_reported_and_caught_up(dirs: Dirs) -> None:
    dirs.mirror.rmdir()
    j = journal(dirs, mirror=True)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    status = j.status()
    assert status.target_reachable
    assert status.target_pending == 0
    assert status.mirror_reachable is False
    assert status.mirror_pending == 1
    assert not status.ok
    dirs.mirror.mkdir()
    assert j.flush().ok
    assert [e["seq"] for e in lines(dirs.mirror / "assist.jsonl")] == [1]


def test_status_without_mirror(dirs: Dirs) -> None:
    status = journal(dirs).status()
    assert status.mirror_reachable is None
    assert status.mirror_pending == 0
    assert status.ok


def test_seq_continues_from_target_when_local_copy_was_lost(dirs: Dirs) -> None:
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")
    (dirs.local / "assist.jsonl").unlink()
    assert journal(dirs).record(Kind.ERASE, object_ref="m:3", sub=ANNA, reason="r").seq == 3
    assert [e["seq"] for e in lines(dirs.target / "assist.jsonl")] == [1, 2, 3]


def test_torn_last_line_is_ignored_and_repaired(dirs: Dirs) -> None:
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    for d in (dirs.target, dirs.local):
        with (d / "assist.jsonl").open("a", encoding="utf-8") as fh:
            fh.write('{"id": "torn", "seq": 2')
    assert [e.seq for e in read_journal("assist", [dirs.target, dirs.local])] == [1]
    assert j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r").seq == 2
    for d in (dirs.target, dirs.local):
        assert [e["seq"] for e in lines(d / "assist.jsonl")] == [1, 2]


def test_concurrent_writers_get_unique_contiguous_seq(dirs: Dirs) -> None:
    errors: list[BaseException] = []

    def work(worker: int) -> None:
        try:
            j = journal(dirs)
            for i in range(10):
                j.record(Kind.ERASE, object_ref=f"m:{worker}-{i}", sub=ANNA, reason="r")
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(w,)) for w in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    for d in (dirs.target, dirs.local):
        assert [e["seq"] for e in lines(d / "assist.jsonl")] == list(range(1, 41))


# --- stale or lost local copy, damaged places ---------------------------------


def unmount(d: Path) -> Path:
    away = d.with_name(d.name + ".unmounted")
    d.rename(away)
    return away


def test_stale_local_copy_and_unreachable_target_keep_seq_unique(dirs: Dirs) -> None:
    """Local copy from the same VM backup, backup target down (sicherheit 4.9 (2))."""
    store = seeded_store()
    j = journal(dirs)
    erase(store, j, "1")  # seq 1
    snapshot = (dirs.local / "assist.jsonl").read_bytes()
    backup = copy.deepcopy(store)
    erase(store, j, "3")  # seq 2, at the target
    # the VM backup comes back: module database and local copy hold seq 1 only
    store = copy.deepcopy(backup)
    (dirs.local / "assist.jsonl").write_bytes(snapshot)
    away = unmount(dirs.target)

    erase(store, j, "2")  # recorded while the target is down
    assert store.applied_seq == 2  # provisional, the target holds another seq 2
    away.rename(dirs.target)

    # the journal is not stuck: record, flush and the readers work again
    erase(store, j, "4")
    status = j.flush()
    assert status.target is PlaceState.OK
    assert status.target_pending == 0
    assert status.renumbered_from == 2
    assert not status.ok  # the module state is older than the journal
    target = lines(dirs.target / "assist.jsonl")
    assert [e["seq"] for e in target] == [1, 2, 3, 4]
    assert [e["object_ref"] for e in target] == ["memory:1", "memory:3", "memory:2", "memory:4"]
    assert target[2]["provisional_seq"] == 2
    assert "provisional_seq" not in target[3]
    read = j.entries()
    assert read.unavailable == ()
    assert [e.object_ref for e in read.entries] == [
        "memory:1",
        "memory:3",
        "memory:2",
        "memory:4",
    ]
    assert read_journal("assist", [dirs.target, dirs.local]) == list(read.entries)

    # recover-snapshot: the replay rewinds behind the renumbered entry, so the
    # deletion journaled at the target after the snapshot (memory:3) applies too
    restored = copy.deepcopy(store)
    assert "3" in restored.objects
    result = replay(
        read.entries,
        applied_seq=restored.applied_seq,
        handler=handler_for(restored),
        trigger=ReplayTrigger.RECOVER_SNAPSHOT,
    )
    assert result.replayed_from == 1
    assert "3" not in restored.objects
    assert set(restored.objects) == {"r1"}
    assert restored.applied_seq == 4
    j.acknowledge_renumbering()
    assert j.status().ok


def test_lost_local_copy_and_unreachable_target_never_report_delivered(dirs: Dirs) -> None:
    j = journal(dirs)
    for i in range(3):
        j.record(Kind.ERASE, object_ref=f"m:{i}", sub=ANNA, reason="r")
    (dirs.local / "assist.jsonl").unlink()  # new volume or migration
    away = unmount(dirs.target)
    lost = j.record(Kind.ERASE, object_ref="m:x", sub=ANNA, reason="r")
    away.rename(dirs.target)

    status = j.status()
    assert status.target is PlaceState.OK
    assert status.target_pending == 1  # compared by entry, not by seq
    assert not status.ok

    j.flush()
    target = read_journal("assist", [dirs.target])
    assert [e.object_ref for e in target] == ["m:0", "m:1", "m:2", "m:x"]
    assert target[-1].id == lost.id
    assert target[-1].seq == 4
    assert target[-1].provisional_seq == lost.seq
    assert j.record(Kind.ERASE, object_ref="m:y", sub=ANNA, reason="r").seq == 5


def test_reachable_mirror_counts_when_the_local_copy_was_lost(dirs: Dirs) -> None:
    j = journal(dirs, mirror=True)
    for i in range(3):
        j.record(Kind.ERASE, object_ref=f"m:{i}", sub=ANNA, reason="r")
    (dirs.local / "assist.jsonl").unlink()
    away = unmount(dirs.target)
    assert j.record(Kind.ERASE, object_ref="m:x", sub=ANNA, reason="r").seq == 4
    away.rename(dirs.target)
    status = j.flush()
    assert status.ok
    assert status.renumbered_from is None
    assert [e["seq"] for e in lines(dirs.target / "assist.jsonl")] == [1, 2, 3, 4]


def test_corrupt_target_buffers_locally_and_is_reported(dirs: Dirs) -> None:
    # Every module mounts the shared directory: a bad line in another module's
    # file must not block that module's deletions (denial of Art. 17).
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    with (dirs.target / "assist.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("planted by another module\n")

    entry = j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")
    assert entry.seq == 2
    assert [e["seq"] for e in lines(dirs.local / "assist.jsonl")] == [1, 2]
    status = j.status()
    assert status.target is PlaceState.CORRUPT
    assert status.target_reachable
    assert status.target_pending == 2
    assert not status.ok
    assert any("target" in p and "line 2" in p for p in status.problems)
    assert j.flush().target is PlaceState.CORRUPT

    # replay stays fail-closed on the damaged place
    with pytest.raises(JournalCorruptError):
        read_journal("assist", [dirs.target, dirs.local])
    with pytest.raises(JournalCorruptError):
        j.entries()

    # repair: remove the planted line; the backlog is delivered
    good = (dirs.target / "assist.jsonl").read_text(encoding="utf-8").splitlines()[:1]
    (dirs.target / "assist.jsonl").write_text("\n".join(good) + "\n", encoding="utf-8")
    assert j.flush().ok
    assert [e["seq"] for e in lines(dirs.target / "assist.jsonl")] == [1, 2]


def test_conflicting_target_is_reported_not_raised(dirs: Dirs) -> None:
    j = journal(dirs, mirror=True)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    record = lines(dirs.mirror / "assist.jsonl")[0]
    record["id"] = "0b6c3f5e-2d7a-4c1b-9e8f-5a4d3c2b1a09"
    with (dirs.mirror / "assist.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    status = j.status()
    assert status.mirror is PlaceState.CORRUPT
    assert status.target is PlaceState.OK
    assert not status.ok
    assert j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r").seq == 2
    assert [e["seq"] for e in lines(dirs.target / "assist.jsonl")] == [1, 2]


def test_status_reports_a_missing_or_damaged_local_copy(dirs: Dirs) -> None:
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    (dirs.local / "assist.jsonl").write_text("damaged\n", encoding="utf-8")
    status = j.status()
    assert status.local is PlaceState.CORRUPT
    assert not status.ok
    with pytest.raises(JournalCorruptError):
        j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")
    (dirs.local / "assist.jsonl").unlink()
    (dirs.local / ".assist.lock").unlink()
    (dirs.local / ".assist.final").unlink()
    dirs.local.rmdir()
    status = j.status()
    assert status.local is PlaceState.UNREACHABLE
    assert not status.ok


def test_record_reads_every_place_once(dirs: Dirs, monkeypatch: pytest.MonkeyPatch) -> None:
    j = journal(dirs, mirror=True)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    opened: list[str] = []
    real_open = os.open

    def counting_open(path: object, flags: int, *args: int) -> int:
        if str(path).endswith("assist.jsonl") and not flags & os.O_APPEND:
            opened.append(str(path))
        return real_open(path, flags, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "open", counting_open)
    j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")
    assert len(opened) == 3  # local copy, target and mirror, once each


# --- reading -----------------------------------------------------------------


def test_read_journal_takes_the_union_without_duplicates(dirs: Dirs) -> None:
    j = journal(dirs, mirror=True)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    dirs.target.rename(dirs.target.with_name("gone"))
    j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")
    entries = read_journal("assist", [dirs.mirror, dirs.local])
    assert [e.seq for e in entries] == [1, 2]
    assert all(isinstance(e, JournalEntry) for e in entries)
    read = j.entries()
    assert list(read.entries) == entries
    assert read.unavailable == ("target",)
    assert read.provisional


def test_read_journal_of_an_empty_directory_is_empty(dirs: Dirs) -> None:
    # an existing directory without a file for the module: nothing journaled yet
    assert read_journal("assist", [dirs.target, dirs.local]) == []


def test_read_journal_refuses_a_missing_directory(dirs: Dirs) -> None:
    # A target that is not mounted must never look like an empty journal: the
    # replay would end with applied=0 and the deleted data would stay back.
    journal(dirs).record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    with pytest.raises(JournalUnavailableError):
        read_journal("assist", [dirs.target.parent / "not-mounted", dirs.local])
    with pytest.raises(JournalUnavailableError):
        read_journal("assist", [dirs.target / "assist.jsonl"])  # a file, not a directory


def test_read_journal_refuses_none_as_source(dirs: Dirs) -> None:
    with pytest.raises(TypeError, match="director"):
        read_journal("assist", [dirs.target, None])  # type: ignore[list-item]


def test_entries_reports_unavailable_places_instead_of_raising(dirs: Dirs) -> None:
    if os.geteuid() == 0:
        pytest.skip("permission bits do not bind the superuser")
    j = journal(dirs, mirror=True)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    dirs.target.chmod(0)
    try:
        read = j.entries()
    finally:
        dirs.target.chmod(stat.S_IRWXU)
    assert [e.seq for e in read.entries] == [1]
    assert read.unavailable == ("target",)
    assert read.provisional
    complete = j.entries()
    assert complete.unavailable == ()
    assert not complete.provisional


def test_conflicting_entries_for_one_id_fail_closed(dirs: Dirs) -> None:
    journal(dirs).record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    record = lines(dirs.local / "assist.jsonl")[0]
    record["object_ref"] = "m:other"
    (dirs.local / "assist.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(JournalConflictError, match="different entries"):
        read_journal("assist", [dirs.target, dirs.local])


def test_two_entries_for_one_seq_fail_closed(dirs: Dirs) -> None:
    journal(dirs).record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    record = lines(dirs.target / "assist.jsonl")[0]
    record["id"] = "0b6c3f5e-2d7a-4c1b-9e8f-5a4d3c2b1a09"
    with (dirs.target / "assist.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    with pytest.raises(JournalConflictError, match="seq 1"):
        read_journal("assist", [dirs.target])


def test_duplicate_json_keys_fail_closed(dirs: Dirs) -> None:
    journal(dirs).record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    raw = (dirs.target / "assist.jsonl").read_text(encoding="utf-8")
    (dirs.target / "assist.jsonl").write_text(
        raw.replace('"seq":1,', '"seq":5,"seq":1,'), encoding="utf-8"
    )
    with pytest.raises(JournalCorruptError, match="duplicate"):
        read_journal("assist", [dirs.target])


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.update(extra="x"),
        lambda r: r.pop("reason"),
        lambda r: r.update(module="flow"),
        lambda r: r.update(seq=0),
        lambda r: r.update(seq=True),
        lambda r: r.update(seq="1"),
        lambda r: r.update(kind="delete"),
        lambda r: r.update(subject_ref=ANNA),
        lambda r: r.update(at="2026-11-20 09:30:01"),
        lambda r: r.update(id="1"),
        lambda r: r.update(provisional_seq=1),
        lambda r: r.update(provisional_seq=0),
        lambda r: r.update(provisional_seq="1"),
    ],
)
def test_malformed_lines_fail_closed(
    dirs: Dirs, mutate: Callable[[dict[str, object]], None]
) -> None:
    journal(dirs).record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    record = lines(dirs.target / "assist.jsonl")[0]
    mutate(record)
    (dirs.target / "assist.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")
    with pytest.raises(JournalCorruptError):
        read_journal("assist", [dirs.target])


def test_non_json_line_fails_closed(dirs: Dirs) -> None:
    (dirs.target / "assist.jsonl").write_text("not json\n", encoding="utf-8")
    with pytest.raises(JournalCorruptError, match="line 1"):
        read_journal("assist", [dirs.target])


# --- replay after restore ----------------------------------------------------


@dataclass
class ModuleStore:
    """Stand-in for a module database: objects by id plus the applied seq."""

    objects: dict[str, dict[str, object]] = field(default_factory=dict)
    delivered: set[str] = field(default_factory=set)
    applied_seq: int = 0


def erase(
    store: ModuleStore, j: ErasureJournal, object_id: str, reason: str = "user_request"
) -> None:
    sub = str(store.objects[object_id]["owner"])
    # the journal line is written before the deletion commits
    entry = j.record(Kind.ERASE, object_ref=f"memory:{object_id}", sub=sub, reason=reason)
    del store.objects[object_id]
    store.applied_seq = entry.seq


def erase_person(store: ModuleStore, j: ErasureJournal, sub: str) -> None:
    entry = j.record(Kind.ERASE_SUBJECT, object_ref="person", sub=sub, reason="art17")
    for oid in [o for o, v in store.objects.items() if v["owner"] == sub]:
        del store.objects[oid]
    store.applied_seq = entry.seq


def deliver(store: ModuleStore, j: ErasureJournal, reminder: str, due: str) -> None:
    sub = str(store.objects[reminder]["owner"])
    entry = j.record(
        Kind.DELIVERY, object_ref=f"reminder:{reminder}@{due}", sub=sub, reason="delivered"
    )
    store.delivered.add(f"{reminder}@{due}")
    store.applied_seq = entry.seq


def handler_for(store: ModuleStore) -> Callable[[JournalEntry], None]:
    def apply(entry: JournalEntry) -> None:
        if entry.kind is Kind.ERASE:
            store.objects.pop(entry.object_ref.removeprefix("memory:"), None)
        elif entry.kind is Kind.ERASE_SUBJECT:
            owners = {str(v["owner"]) for v in store.objects.values()}
            match = [s for s in owners if KEY.matches(s, entry.subject_ref)]
            for oid in [o for o, v in store.objects.items() if v["owner"] in match]:
                del store.objects[oid]
        elif entry.kind is Kind.DELIVERY:
            store.delivered.add(entry.object_ref.removeprefix("reminder:"))
        store.applied_seq = entry.seq

    return apply


def seeded_store() -> ModuleStore:
    store = ModuleStore()
    store.objects = {
        "1": {"owner": ANNA, "content": "marker-anna-1"},
        "2": {"owner": ANNA, "content": "marker-anna-2"},
        "3": {"owner": BERND, "content": "marker-bernd-3"},
        "4": {"owner": BERND, "content": "marker-bernd-4"},
        "r1": {"owner": ANNA, "content": "reminder"},
    }
    return store


def test_replay_after_simulated_restore_removes_journaled_objects(dirs: Dirs) -> None:
    store = seeded_store()
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="memory:0", sub=BERND, reason="user_request")
    store.applied_seq = 1
    backup = copy.deepcopy(store)  # backup point S

    erase(store, j, "1")
    erase_person(store, j, BERND)
    deliver(store, j, "r1", "2026-11-21T08:00:00Z")
    assert set(store.objects) == {"2", "r1"}

    restored = copy.deepcopy(backup)  # restore of S brings the objects back
    assert {"1", "3", "4"} <= set(restored.objects)

    result = replay(
        read_journal("assist", [dirs.target]),
        applied_seq=restored.applied_seq,
        handler=handler_for(restored),
        trigger=ReplayTrigger.RESTORE,
    )
    assert set(restored.objects) == {"2", "r1"}
    assert restored.delivered == {"r1@2026-11-21T08:00:00Z"}
    assert restored.applied_seq == 4
    assert result.last_seq == 4
    assert result.applied == 3
    assert result.by_kind == {"erase": 1, "erase_subject": 1, "delivery": 1}
    assert result.trigger is ReplayTrigger.RESTORE
    markers = json.dumps(restored.objects)
    assert "marker-anna-1" not in markers
    assert "marker-bernd" not in markers

    again = replay(
        read_journal("assist", [dirs.target]),
        applied_seq=restored.applied_seq,
        handler=handler_for(restored),
        trigger=ReplayTrigger.ROLLBACK,
    )
    assert again.applied == 0
    assert again.last_seq == 4


def test_replay_reads_mirror_and_buffer_after_target_loss(dirs: Dirs) -> None:
    store = seeded_store()
    backup = copy.deepcopy(store)
    j = journal(dirs, mirror=True)
    erase(store, j, "1")
    dirs.target.rename(dirs.target.with_name("lost"))
    erase(store, j, "3")
    restored = copy.deepcopy(backup)
    replay(
        j.entries().entries,
        applied_seq=restored.applied_seq,
        handler=handler_for(restored),
        trigger=ReplayTrigger.RECOVER_SNAPSHOT,
    )
    assert "1" not in restored.objects
    assert "3" not in restored.objects


def test_replay_with_wrong_key_cannot_resolve_subject(dirs: Dirs) -> None:
    store = seeded_store()
    backup = copy.deepcopy(store)
    j = journal(dirs)
    erase_person(store, j, BERND)
    entry = read_journal("assist", [dirs.target])[0]
    owners = {str(v["owner"]) for v in backup.objects.values()}
    assert [s for s in owners if OTHER_KEY.matches(s, entry.subject_ref)] == []


def test_replay_requires_a_named_trigger(dirs: Dirs) -> None:
    journal(dirs).record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    with pytest.raises(TypeError, match="trigger"):
        replay(
            read_journal("assist", [dirs.target]),
            applied_seq=0,
            handler=lambda e: None,
            trigger="restore",  # type: ignore[arg-type]
        )
    assert {t.value for t in ReplayTrigger} == {
        "restore",
        "rollback",
        "recover-snapshot",
        "lifecycle",
    }


def test_replay_refuses_a_gap(dirs: Dirs) -> None:
    j = journal(dirs)
    for i in range(3):
        j.record(Kind.ERASE, object_ref=f"m:{i}", sub=ANNA, reason="r")
    entries = [e for e in read_journal("assist", [dirs.target]) if e.seq != 2]
    seen: list[int] = []
    with pytest.raises(JournalGapError, match="seq 2"):
        replay(
            entries,
            applied_seq=0,
            handler=lambda e: seen.append(e.seq),
            trigger=ReplayTrigger.RESTORE,
        )
    assert seen == []


def test_replay_refuses_mixed_modules(dirs: Dirs) -> None:
    journal(dirs, "assist").record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    journal(dirs, "flow").record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    mixed = read_journal("assist", [dirs.target]) + read_journal("flow", [dirs.target])
    with pytest.raises(ValueError, match="module"):
        replay(mixed, applied_seq=0, handler=lambda e: None, trigger=ReplayTrigger.RESTORE)


def test_replay_stops_at_the_first_failure(dirs: Dirs) -> None:
    j = journal(dirs)
    for i in range(3):
        j.record(Kind.ERASE, object_ref=f"m:{i}", sub=ANNA, reason="r")
    done: list[int] = []

    def flaky(entry: JournalEntry) -> None:
        if entry.seq == 2:
            raise RuntimeError("database gone")
        done.append(entry.seq)

    with pytest.raises(ReplayError) as exc:
        replay(
            read_journal("assist", [dirs.target]),
            applied_seq=0,
            handler=flaky,
            trigger=ReplayTrigger.RESTORE,
        )
    assert done == [1]
    assert exc.value.last_seq == 1
    assert exc.value.failed_seq == 2
    assert isinstance(exc.value.__cause__, RuntimeError)


def test_replay_when_module_is_ahead_applies_nothing(dirs: Dirs) -> None:
    journal(dirs).record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    result = replay(
        read_journal("assist", [dirs.target]),
        applied_seq=5,
        handler=lambda e: pytest.fail("must not apply"),
        trigger=ReplayTrigger.RESTORE,
    )
    assert result.applied == 0
    assert result.last_seq == 5
    # the journal is shorter than the module state: visible to audit and doctor
    assert result.journal_end == 1
    assert result.journal_behind


def test_replay_reports_journal_end(dirs: Dirs) -> None:
    j = journal(dirs)
    for i in range(3):
        j.record(Kind.ERASE, object_ref=f"m:{i}", sub=ANNA, reason="r")
    result = replay(
        read_journal("assist", [dirs.target]),
        applied_seq=1,
        handler=lambda e: None,
        trigger=ReplayTrigger.RESTORE,
    )
    assert (result.replayed_from, result.journal_end, result.last_seq) == (1, 3, 3)
    assert not result.journal_behind


# --- contract schema ---------------------------------------------------------


def test_schema_file_matches_the_writer() -> None:
    path = REPO_ROOT / "schemas" / JOURNAL_SCHEMA
    schema = json.loads(path.read_text(encoding="utf-8"))
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert schema["$id"].endswith("/" + JOURNAL_SCHEMA)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(JournalEntry.FIELDS)
    assert set(schema["properties"]) == set(JournalEntry.FIELDS) | set(JournalEntry.OPTIONAL)
    assert schema["properties"]["kind"]["enum"] == [k.value for k in Kind]


# --- places out of step: outages, restores and changed lines ------------------


class Rig:
    """Target, local copy and mirror that can be unmounted, snapshotted and restored."""

    def __init__(self, root: Path, *, mirror: bool = True) -> None:
        self.target = root / "backup" / "erasure-journal"
        self.local = root / "papaia-erasure"
        self.mirror = root / "offsite" / "erasure-journal"
        for d in (self.target, self.local, self.mirror):
            d.mkdir(parents=True)
        self.audit_rows: list[dict[str, object]] = []
        self.journal = ErasureJournal(
            "assist",
            key=KEY,
            target_dir=self.target,
            local_dir=self.local,
            audit=self.audit_rows.append,
            writer="assist",
            mirror_dir=self.mirror if mirror else None,
            clock=FixedClock(),
        )
        self.recorded: list[JournalEntry] = []

    def places(self) -> list[Path]:
        return [self.target, self.local, self.mirror]

    def down(self, d: Path) -> None:
        if d.exists():
            d.rename(d.with_name(d.name + ".down"))

    def up(self, d: Path) -> None:
        away = d.with_name(d.name + ".down")
        if away.exists():
            away.rename(d)

    def snapshot(self, d: Path) -> bytes:
        f = d / "assist.jsonl"
        return f.read_bytes() if f.exists() else b""

    def restore(self, d: Path, data: bytes) -> None:
        (d / "assist.jsonl").write_bytes(data)

    def record(self, ref: str) -> JournalEntry:
        entry = self.journal.record(Kind.ERASE, object_ref=ref, sub=ANNA, reason="r")
        self.recorded.append(entry)
        return entry

    def ids(self, d: Path) -> set[str]:
        return {e.id for e in read_journal("assist", [d])}


def test_mirror_only_entries_survive_a_local_restore_and_keep_the_mirror_sound(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    for i in range(1, 4):
        rig.record(f"m:{i}")
    rig.down(rig.target)
    rig.record("m:4")
    rig.record("m:5")
    snapshot = rig.snapshot(rig.local)
    for i in range(6, 9):
        rig.record(f"m:{i}")  # local copy and mirror only
    rig.restore(rig.local, snapshot)
    rig.record("m:d")
    rig.up(rig.target)
    rig.down(rig.mirror)
    for ref in ("m:e", "m:f", "m:g"):
        rig.record(ref)
    rig.down(rig.target)
    rig.up(rig.mirror)
    rig.record("m:h")

    status = rig.journal.status()
    assert status.mirror is PlaceState.OK, status.problems
    for d in (rig.local, rig.mirror):
        read_journal("assist", [d])  # neither place became corrupt
    rig.journal.entries()

    rig.up(rig.target)
    status = rig.journal.flush()
    assert (status.target, status.mirror, status.local) == (PlaceState.OK,) * 3
    assert status.target_pending == 0
    assert status.mirror_pending == 0
    assert rig.ids(rig.target) == {e.id for e in rig.recorded}
    assert [e.object_ref for e in rig.journal.entries().entries] == [
        f"m:{i}" for i in range(1, 9)
    ] + ["m:d", "m:e", "m:f", "m:g", "m:h"]


def test_target_replaced_by_an_older_copy_after_renumbering_stays_readable(
    tmp_path: Path,
) -> None:
    rig = Rig(tmp_path)
    rig.record("m:1")
    local_snapshot = rig.snapshot(rig.local)
    rig.record("m:2")
    rig.record("m:3")
    rig.restore(rig.local, local_snapshot)
    rig.down(rig.target)
    rig.down(rig.mirror)
    rig.record("m:x")  # provisional 2, the target holds 2 and 3 already
    rig.up(rig.target)
    rig.up(rig.mirror)
    rig.journal.flush()
    assert rig.journal.status().renumbered_from == 2
    old_target = rig.snapshot(rig.target)
    rig.record("m:4")
    rig.record("m:5")
    # the target is replaced by its older copy; local copy and mirror are newer
    rig.restore(rig.target, old_target)
    for i in range(6, 9):
        rig.record(f"m:{i}")

    read = rig.journal.entries()
    assert len({e.id for e in read.entries}) == len(rig.recorded)
    assert read_journal("assist", rig.places()) == list(read.entries)
    status = rig.journal.flush()
    assert status.target_pending == 0
    rig.journal.acknowledge_renumbering()
    assert rig.journal.status().ok
    # the target's line is final: the local copy holds it once, not on every record
    before = len(lines(rig.local / "assist.jsonl"))
    rig.record("m:9")
    assert len(lines(rig.local / "assist.jsonl")) == before + 1


def test_status_reports_a_target_line_changed_under_an_existing_id(dirs: Dirs) -> None:
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="memory:41", sub=ANNA, reason="r")
    record = lines(dirs.target / "assist.jsonl")[0]
    record["object_ref"] = "memory:999"
    (dirs.target / "assist.jsonl").write_text(json.dumps(record) + "\n", encoding="utf-8")

    status = j.status()
    assert not status.ok
    assert status.problems
    assert all("memory" not in p for p in status.problems)  # no content
    assert not j.flush().ok
    with pytest.raises(JournalConflictError):
        j.entries()


def test_corrupt_mirror_is_never_reported_as_delivered(dirs: Dirs) -> None:
    j = journal(dirs, mirror=True)
    away = unmount(dirs.target)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    (dirs.local / "assist.jsonl").unlink()
    with (dirs.mirror / "assist.jsonl").open("a", encoding="utf-8") as fh:
        fh.write("damaged\n")
    away.rename(dirs.target)
    status = j.flush()
    assert status.mirror is PlaceState.CORRUPT
    assert status.target_pending == 1
    assert not status.ok


def test_status_does_not_wait_for_the_writer_lock(dirs: Dirs) -> None:
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    fd = os.open(dirs.local / ".assist.lock", os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)  # a writer hangs on a dead mount
        result: list[object] = []
        worker = threading.Thread(target=lambda: result.append(j.status()), daemon=True)
        worker.start()
        worker.join(timeout=5)
        assert result, "status() waited for the writer lock"
    finally:
        os.close(fd)


@pytest.mark.parametrize("text", ["²", "٣", "x", "", "0", "-3"])
def test_unreadable_renumbering_marker_counts_as_set(dirs: Dirs, text: str) -> None:
    j = journal(dirs)
    (dirs.local / ".assist.renumbered").write_text(text + "\n", encoding="utf-8")
    status = j.status()
    assert status.renumbered_from == 1
    assert not status.ok


class RandomHistory(Rig):
    """Outages, snapshots and restores in an order drawn from one seed."""

    def __init__(self, root: Path, seed: int) -> None:
        super().__init__(root)
        # a seeded generator makes every failing history reproducible
        self.rnd = random.Random(seed)  # noqa: S311 - not used for security
        self.snapshots: dict[Path, list[bytes]] = {d: [b""] for d in self.places()}
        self.kept: set[str] = set()  # recorded while the target or the mirror was up

    def snapshot(self, d: Path) -> bytes:
        # a restored local volume brings back its final marker with the lines
        if d != self.local:
            return super().snapshot(d)
        marker = d / ".assist.final"
        return super().snapshot(d) + b"\0" + (marker.read_bytes() if marker.exists() else b"")

    def restore(self, d: Path, data: bytes) -> None:
        if d != self.local:
            super().restore(d, data)
            return
        journal_bytes, _, marker = data.partition(b"\0")
        super().restore(d, journal_bytes)
        (d / ".assist.final").write_bytes(marker)

    def step(self, op: str) -> None:
        place = self.rnd.choice([self.target, self.mirror])
        if op == "record":
            entry = self.record(f"m:{len(self.recorded)}")
            if self.target.is_dir() or self.mirror.is_dir():
                self.kept.add(entry.id)
        elif op in ("down", "up"):
            getattr(self, op)(place)
        elif op == "snap":
            for d in self.places():
                if d.is_dir():
                    self.snapshots[d].append(self.snapshot(d))
        elif op == "restore_local" or (op == "restore_target" and self.target.is_dir()):
            d = self.local if op == "restore_local" else self.target
            self.restore(d, self.rnd.choice(self.snapshots[d][-3:]))
        elif op == "flush":
            self.journal.flush()

    def check_places(self) -> None:
        # no place the writer touches becomes corrupt or conflicting, and a
        # status that is ok always means a replay can read every place
        for d in self.places():
            if d.is_dir():
                read_journal("assist", [d])
        status = self.journal.status()
        states = {status.local, status.target, status.mirror}
        assert states <= {PlaceState.OK, PlaceState.UNREACHABLE}, status
        if status.ok:
            read_journal("assist", self.places())


def run_random_history(root: Path, seed: int, *, restore_target: bool) -> None:
    rig = RandomHistory(root, seed)
    ops = ["record"] * 4 + ["down", "down", "up", "up", "snap", "snap", "restore_local", "flush"]
    if restore_target:
        ops.append("restore_target")
    for _ in range(40):
        rig.step(rig.rnd.choice(ops))
        rig.check_places()

    rig.up(rig.target)
    rig.up(rig.mirror)
    held = set().union(*(rig.ids(d) for d in rig.places()))
    status = rig.journal.flush()
    assert (status.local, status.target, status.mirror) == (PlaceState.OK,) * 3, status
    assert (status.target_pending, status.mirror_pending) == (0, 0), status
    at_target = rig.ids(rig.target)
    assert held <= at_target
    if not restore_target:
        assert rig.kept <= at_target
    read = rig.journal.entries()
    assert {e.id for e in read.entries} == at_target
    assert read_journal("assist", rig.places()) == list(read.entries)
    rig.journal.acknowledge_renumbering()
    assert rig.journal.status().ok


@pytest.mark.parametrize("restore_target", [False, True])
@pytest.mark.parametrize("block", range(4))
def test_random_outages_and_restores_keep_every_place_sound(
    tmp_path: Path, block: int, restore_target: bool
) -> None:
    for seed in range(block * 100, block * 100 + 100):
        try:
            run_random_history(tmp_path / str(seed), seed, restore_target=restore_target)
        except AssertionError as exc:
            raise AssertionError(f"seed {seed}: {exc}") from exc


def test_the_target_line_of_an_entry_is_final(dirs: Dirs) -> None:
    # The local copy holds an entry under the seq an earlier target gave it; the
    # target (replaced by an older copy, then delivered again) holds it under
    # another seq, and that earlier number now belongs to another entry.
    j = journal(dirs, mirror=True)
    y = j.record(Kind.ERASE, object_ref="m:y", sub=ANNA, reason="r")
    x = j.record(Kind.ERASE, object_ref="m:x", sub=ANNA, reason="r")
    old = replace(x, seq=1, provisional_seq=5)
    for d in (dirs.local, dirs.mirror):
        (d / "assist.jsonl").write_text(old.to_line(), encoding="utf-8")
    assert [(e.id, e.seq) for e in read_journal("assist", [dirs.target])] == [
        (y.id, 1),
        (x.id, 2),
    ]

    read = j.entries()
    assert [(e.id, e.seq) for e in read.entries] == [(y.id, 1), (x.id, 2)]
    assert read_journal("assist", [dirs.target, dirs.local, dirs.mirror]) == list(read.entries)
    assert j.record(Kind.ERASE, object_ref="m:z", sub=ANNA, reason="r").seq == 3
    status = j.flush()
    assert status.ok
    assert read_journal("assist", [dirs.local, dirs.mirror]) == read_journal(
        "assist", [dirs.target]
    )
    size = len(lines(dirs.local / "assist.jsonl"))
    j.record(Kind.ERASE, object_ref="m:w", sub=ANNA, reason="r")
    assert len(lines(dirs.local / "assist.jsonl")) == size + 1


def swap_seq(path: Path, first: int, second: int) -> None:
    """Swap the seq of two lines in place, as a writer outside the module could."""
    records = lines(path)
    for record in records:
        if record["seq"] in (first, second):
            record["seq"] = second if record["seq"] == first else first
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def test_seq_rewritten_at_the_target_is_a_conflict_not_taken_over(tmp_path: Path) -> None:
    rig = Rig(tmp_path)
    for i in range(1, 6):
        rig.record(f"memory:{i}")
    before = {d: read_journal("assist", [d]) for d in (rig.local, rig.mirror)}
    swap_seq(rig.target / "assist.jsonl", 2, 5)

    status = rig.journal.flush()
    assert status.target is PlaceState.CONFLICT
    assert not status.ok
    assert all("memory" not in p for p in status.problems)  # no content
    # neither the local copy nor the mirror follows the rewritten target
    for d, entries in before.items():
        assert read_journal("assist", [d]) == entries
    with pytest.raises(JournalConflictError):
        rig.journal.entries()

    # deletions still go ahead: the entry is journaled in the local copy and the mirror
    entry = rig.record("memory:6")
    assert entry.id in rig.ids(rig.local)
    assert entry.id in rig.ids(rig.mirror)
    assert entry.id not in rig.ids(rig.target)
    assert rig.journal.status().target is PlaceState.CONFLICT


def test_seq_rewritten_at_the_target_is_a_conflict_without_a_mirror(dirs: Dirs) -> None:
    j = journal(dirs)
    for i in range(1, 4):
        j.record(Kind.ERASE, object_ref=f"memory:{i}", sub=ANNA, reason="r")
    swap_seq(dirs.target / "assist.jsonl", 1, 3)
    status = j.status()
    assert status.target is PlaceState.CONFLICT
    assert not status.ok
    assert [e.seq for e in read_journal("assist", [dirs.local])] == [1, 2, 3]


def test_provisional_entries_may_still_move_at_the_target(dirs: Dirs) -> None:
    # only lines the local copy holds as the target's line are final
    j = journal(dirs, mirror=True)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    snapshot = (dirs.local / "assist.jsonl").read_bytes()
    marker = (dirs.local / ".assist.final").read_bytes()
    j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")
    (dirs.local / "assist.jsonl").write_bytes(snapshot)  # the whole volume comes back
    (dirs.local / ".assist.final").write_bytes(marker)
    away = unmount(dirs.target)
    mirror_away = unmount(dirs.mirror)
    x = j.record(Kind.ERASE, object_ref="m:x", sub=ANNA, reason="r")
    assert x.seq == 2
    away.rename(dirs.target)
    mirror_away.rename(dirs.mirror)
    status = j.flush()
    assert status.target is PlaceState.OK
    assert status.renumbered_from == 2
    assert {e.id: e.seq for e in read_journal("assist", [dirs.local])}[x.id] == 3


def test_huge_renumbering_marker_counts_as_set(dirs: Dirs) -> None:
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    (dirs.local / ".assist.renumbered").write_text("9" * 5000 + "\n", encoding="ascii")
    status = j.status()
    assert status.renumbered_from == 1
    assert not status.ok
    assert j.flush().renumbered_from == 1
    j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")


@pytest.mark.parametrize("text", ["9" * 5000, "x", "", "0 x", "1"])
def test_unreadable_final_marker_never_breaks_the_writer(dirs: Dirs, text: str) -> None:
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    (dirs.local / ".assist.final").write_text(text + "\n", encoding="ascii")
    assert j.status().ok
    j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")
    assert j.flush().ok


def test_no_renumbering_marker_for_entries_the_target_did_not_take(
    dirs: Dirs, monkeypatch: pytest.MonkeyPatch
) -> None:
    j = journal(dirs)
    j.record(Kind.ERASE, object_ref="m:1", sub=ANNA, reason="r")
    snapshot = (dirs.local / "assist.jsonl").read_bytes()
    j.record(Kind.ERASE, object_ref="m:2", sub=ANNA, reason="r")
    (dirs.local / "assist.jsonl").write_bytes(snapshot)
    away = unmount(dirs.target)
    j.record(Kind.ERASE, object_ref="m:x", sub=ANNA, reason="r")  # provisional 2
    away.rename(dirs.target)

    real = erasure_journal._place_view

    def refusing(module: str, view: list[JournalEntry]) -> dict[str, JournalEntry]:
        view = list(view)
        if any(e.provisional_seq is not None for e in view):
            raise JournalConflictError("refused")  # the target view does not take the move
        return real(module, view)

    monkeypatch.setattr(erasure_journal, "_place_view", refusing)
    status = j.flush()
    assert status.renumbered_from is None
    assert status.target_pending == 1
    assert not (dirs.local / ".assist.renumbered").exists()
