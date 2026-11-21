"""Retention run of the erasure journal (sicherheit 4.9, betrieb BE-16, RE-86)."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from papaia_kit.audit import validate_event
from papaia_kit.audit.outbox import prepare_row
from papaia_kit.erasure import (
    OFFSITE_RETENTION_DAYS,
    RETENTION_MARGIN_DAYS,
    ErasureJournal,
    ErasureKey,
    JournalEntry,
    JournalGapError,
    JournalUnavailableError,
    Kind,
    PlaceState,
    ReplayTrigger,
    RetentionResult,
    read_journal,
    replay,
)

KEY = ErasureKey(hashlib.sha256(b"test-installation-key").digest())
ANNA = "8f14e45f-ceea-467a-9a3c-2b1e7f6d4c10"
CID = "0193a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b"
START = datetime(2026, 1, 5, 8, 0, 0, tzinfo=UTC)


class Clock:
    """A clock the test moves forward; every reading advances one second."""

    def __init__(self) -> None:
        self.now = START

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now

    def advance(self, days: int) -> None:
        self.now += timedelta(days=days)


@dataclass
class Rig:
    root: Path
    clock: Clock = field(default_factory=Clock)
    rows: list[dict[str, object]] = field(default_factory=list)

    def __post_init__(self) -> None:
        for d in (self.target, self.local, self.mirror):
            d.mkdir(parents=True)

    @property
    def target(self) -> Path:
        return self.root / "backup" / "erasure-journal"

    @property
    def local(self) -> Path:
        return self.root / "papaia-erasure"

    @property
    def mirror(self) -> Path:
        return self.root / "offsite" / "erasure-journal"

    def journal(self, *, mirror: bool = False) -> ErasureJournal:
        return ErasureJournal(
            "assist",
            key=KEY,
            target_dir=self.target,
            local_dir=self.local,
            mirror_dir=self.mirror if mirror else None,
            audit=self.rows.append,
            writer="assist",
            clock=self.clock,
        )

    def unmount(self, d: Path) -> None:
        d.rename(d.with_name(d.name + ".unmounted"))

    def mount(self, d: Path) -> None:
        d.with_name(d.name + ".unmounted").rename(d)

    def lines(self, d: Path) -> list[dict[str, object]]:
        path = d / "assist.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="ascii").splitlines()]

    def seqs(self, d: Path) -> list[int]:
        return [int(str(line["seq"])) for line in self.lines(d)]


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path)


def erase(j: ErasureJournal, object_id: str) -> JournalEntry:
    return j.record(Kind.ERASE, object_ref=f"memory:{object_id}", sub=ANNA, reason="user_request")


def old_and_new(rig: Rig, j: ErasureJournal, *, old: int = 5, new: int = 2) -> None:
    """``old`` entries at START, then ``new`` entries 200 days later."""
    for n in range(old):
        erase(j, f"old-{n}")
    rig.clock.advance(200)
    for n in range(new):
        erase(j, f"new-{n}")


def recent_point(rig: Rig) -> datetime:
    return rig.clock.now - timedelta(days=7)


# --- what is removed ------------------------------------------------------------


def test_defaults_follow_the_specification() -> None:
    assert OFFSITE_RETENTION_DAYS == 90
    assert RETENTION_MARGIN_DAYS == 30


def test_entries_older_than_both_windows_are_removed_everywhere(rig: Rig) -> None:
    j = rig.journal(mirror=True)
    old_and_new(rig, j)
    result = j.retain(oldest_restore_point=recent_point(rig))
    assert isinstance(result, RetentionResult)
    assert result.through_seq == 5
    assert result.removed == {"target": 5, "local copy": 5, "mirror": 5}
    assert result.skipped == ()
    for d in (rig.target, rig.local, rig.mirror):
        assert rig.seqs(d) == [6, 7]
    assert j.status().ok
    # a second run finds nothing more to remove
    again = j.retain(oldest_restore_point=recent_point(rig))
    assert again.through_seq == 0
    assert again.removed == {"target": 0, "local copy": 0, "mirror": 0}


def test_cutoff_is_the_earlier_of_restore_point_and_offsite_window(rig: Rig) -> None:
    j = rig.journal()
    old_and_new(rig, j)
    # an old restore point: point - 30 days is earlier than now - (45 + 30) days
    point = rig.clock.now - timedelta(days=60)
    result = j.retain(oldest_restore_point=point, offsite_retention_days=45)
    expected = point - timedelta(days=RETENTION_MARGIN_DAYS)
    assert result.cutoff == f"{expected:%Y-%m-%dT%H:%M:%S}.000Z"
    # a recent restore point: the offsite window decides (the run reads the clock once)
    now = rig.clock.now + timedelta(seconds=1)
    result = j.retain(oldest_restore_point=recent_point(rig), offsite_retention_days=45)
    expected = now - timedelta(days=45 + RETENTION_MARGIN_DAYS)
    assert result.cutoff == f"{expected:%Y-%m-%dT%H:%M:%S}.000Z"


def test_long_offsite_retention_keeps_old_entries(rig: Rig) -> None:
    j = rig.journal()
    old_and_new(rig, j)
    result = j.retain(oldest_restore_point=recent_point(rig), offsite_retention_days=365)
    assert result.through_seq == 0
    assert rig.seqs(rig.target) == [1, 2, 3, 4, 5, 6, 7]


def test_old_restore_point_keeps_old_entries(rig: Rig) -> None:
    j = rig.journal()
    old_and_new(rig, j)
    result = j.retain(oldest_restore_point=START + timedelta(days=10))
    assert result.through_seq == 0
    assert rig.seqs(rig.target) == [1, 2, 3, 4, 5, 6, 7]
    assert rig.seqs(rig.local) == [1, 2, 3, 4, 5, 6, 7]


def test_a_file_is_never_emptied(rig: Rig) -> None:
    j = rig.journal(mirror=True)
    old_and_new(rig, j, old=4, new=0)
    rig.clock.advance(400)
    result = j.retain(oldest_restore_point=recent_point(rig))
    assert result.through_seq == 3
    for d in (rig.target, rig.local, rig.mirror):
        assert rig.seqs(d) == [4]


def test_only_a_prefix_by_seq_is_removed(rig: Rig) -> None:
    """An old entry behind a new one stays, so the journal never gets a gap."""
    j = rig.journal()
    erase(j, "1")
    rig.clock.advance(200)
    erase(j, "2")
    rig.clock.advance(-200)
    erase(j, "3")  # old time stamp behind a new entry
    rig.clock.advance(200)
    erase(j, "4")
    result = j.retain(oldest_restore_point=recent_point(rig))
    assert result.through_seq == 1
    assert rig.seqs(rig.target) == [2, 3, 4]


# --- lines of one entry ---------------------------------------------------------


def entry(seq: int, at: datetime, *, provisional_seq: int | None = None) -> JournalEntry:
    return JournalEntry(
        id=str(uuid.uuid4()),
        module="assist",
        seq=seq,
        kind=Kind.ERASE,
        object_ref=f"memory:{seq}",
        subject_ref=KEY.subject_ref(ANNA),
        at=f"{at:%Y-%m-%dT%H:%M:%S}.000Z",
        reason="user_request",
        provisional_seq=provisional_seq,
    )


def write(path: Path, entries: list[JournalEntry]) -> None:
    path.write_text("".join(e.to_line() for e in entries), encoding="ascii")


def test_every_line_of_a_kept_entry_stays_together(rig: Rig) -> None:
    """A renumbered entry keeps its local line, its target line and the seqs it rewinds to."""
    old = START
    new = START + timedelta(days=200)
    a = entry(1, old)
    c = entry(2, old)
    b_first = entry(2, new)  # handed out while the target held c under 2
    b_final = replace(b_first, seq=3, provisional_seq=2)
    d = entry(4, new)
    write(rig.target / "assist.jsonl", [a, c, b_final, d])
    write(rig.local / "assist.jsonl", [a, b_first, c, b_final, d])
    rig.clock.now = new + timedelta(days=10)
    j = rig.journal()
    result = j.retain(oldest_restore_point=recent_point(rig))
    # c is old but b rewinds a replay to seq 1, so seq 2 has to stay
    assert result.through_seq == 1
    assert rig.seqs(rig.target) == [2, 3, 4]
    assert [line["id"] for line in rig.lines(rig.local)] == [b_first.id, c.id, b_final.id, d.id]
    # a module that stored b's provisional seq 2 replays from seq 1: c, b and d
    applied: list[int] = []
    outcome = replay(
        read_journal("assist", [rig.target, rig.local]),
        applied_seq=2,
        handler=lambda e: applied.append(e.seq),
        trigger=ReplayTrigger.RESTORE,
    )
    assert applied == [2, 3, 4]
    assert outcome.replayed_from == 1


def test_all_lines_of_a_removed_entry_go(rig: Rig) -> None:
    old = START
    a = entry(1, old)
    c = entry(2, old)
    b_first = entry(2, old)
    b_final = replace(b_first, seq=3, provisional_seq=2)
    d = entry(4, old + timedelta(days=200))
    write(rig.target / "assist.jsonl", [a, c, b_final, d])
    write(rig.local / "assist.jsonl", [a, b_first, c, b_final, d])
    rig.clock.now = old + timedelta(days=210)
    j = rig.journal()
    assert j.retain(oldest_restore_point=recent_point(rig)).through_seq == 3
    assert [line["id"] for line in rig.lines(rig.local)] == [d.id]
    assert [line["id"] for line in rig.lines(rig.target)] == [d.id]


# --- seq and replay after retention (ticket tests) -----------------------------------


def test_seq_continues_after_retention_while_the_target_is_unreachable(rig: Rig) -> None:
    j = rig.journal(mirror=True)
    old_and_new(rig, j)
    j.retain(oldest_restore_point=recent_point(rig))
    rig.unmount(rig.target)
    buffered = erase(j, "after")
    assert buffered.seq == 8
    status = j.status()
    assert status.target is PlaceState.UNREACHABLE
    assert not status.ok  # pending counts are an upper bound while the target is away
    rig.mount(rig.target)
    j.flush()
    assert rig.seqs(rig.target) == [6, 7, 8]
    assert "provisional_seq" not in rig.lines(rig.target)[-1]
    status = j.status()
    assert status.ok
    assert status.renumbered_from is None
    assert erase(j, "next").seq == 9


def test_seq_continues_when_only_the_local_copy_is_left(rig: Rig) -> None:
    """Without target and mirror the local copy alone still knows the last seq."""
    j = rig.journal(mirror=True)
    old_and_new(rig, j, old=3, new=0)
    rig.clock.advance(400)
    j.retain(oldest_restore_point=recent_point(rig))
    assert rig.seqs(rig.local) == [3]
    rig.unmount(rig.target)
    rig.unmount(rig.mirror)
    assert erase(j, "after").seq == 4


def test_retention_refuses_to_run_without_the_target(rig: Rig) -> None:
    j = rig.journal()
    old_and_new(rig, j)
    before = (rig.local / "assist.jsonl").read_bytes()
    rig.unmount(rig.target)
    rows_before = len(rig.rows)
    with pytest.raises(JournalUnavailableError):
        j.retain(oldest_restore_point=recent_point(rig), correlation_id=CID)
    assert (rig.local / "assist.jsonl").read_bytes() == before
    row = rig.rows[rows_before]
    assert row["event"] == "retention_run"
    assert row["result"] == "error"
    assert row["error_code"] == "PK-UPSTREAM-001"
    assert erase(j, "after").seq == 8


@dataclass
class Store:
    objects: set[str]
    applied_seq: int = 0


def handler(store: Store) -> Callable[[JournalEntry], None]:
    def apply(e: JournalEntry) -> None:
        store.objects.discard(e.object_ref.removeprefix("memory:"))
        store.applied_seq = e.seq

    return apply


def test_replay_of_a_retained_journal_from_a_restore_point_inside_the_window(rig: Rig) -> None:
    j = rig.journal(mirror=True)
    store = Store({f"old-{n}" for n in range(3)} | {f"new-{n}" for n in range(3)})
    for n in range(3):
        store.applied_seq = erase(j, f"old-{n}").seq
        store.objects.discard(f"old-{n}")
    rig.clock.advance(150)
    point_time = rig.clock.now
    point = copy.deepcopy(store)  # restore point inside the window
    for n in range(3):
        store.applied_seq = erase(j, f"new-{n}").seq
        store.objects.discard(f"new-{n}")
    rig.clock.advance(10)
    result = j.retain(oldest_restore_point=point_time)
    assert result.through_seq == 3
    assert rig.seqs(rig.target) == [4, 5, 6]

    restored = copy.deepcopy(point)
    assert {"new-0", "new-1", "new-2"} <= restored.objects
    read = j.entries()
    assert not read.provisional
    outcome = replay(
        read.entries,
        applied_seq=restored.applied_seq,
        handler=handler(restored),
        trigger=ReplayTrigger.RESTORE,
    )
    assert restored.objects == set()
    assert outcome.applied == 3
    assert outcome.last_seq == 6
    # the same from target and mirror alone (restore reads both, RE-86)
    again = copy.deepcopy(point)
    replay(
        read_journal("assist", [rig.target, rig.mirror]),
        applied_seq=again.applied_seq,
        handler=handler(again),
        trigger=ReplayTrigger.RECOVER_SNAPSHOT,
    )
    assert again.objects == set()


def test_replay_from_a_point_older_than_the_window_refuses(rig: Rig) -> None:
    j = rig.journal()
    old_and_new(rig, j)
    j.retain(oldest_restore_point=recent_point(rig))
    with pytest.raises(JournalGapError):
        replay(
            read_journal("assist", [rig.target]),
            applied_seq=1,
            handler=lambda e: None,
            trigger=ReplayTrigger.RESTORE,
        )


# --- places that missed the run -------------------------------------------------


def test_a_mirror_that_missed_the_run_is_not_delivered_again(rig: Rig) -> None:
    j = rig.journal(mirror=True)
    old_and_new(rig, j)
    rig.unmount(rig.mirror)
    result = j.retain(oldest_restore_point=recent_point(rig))
    assert result.skipped == ("mirror",)
    assert result.removed == {"target": 5, "local copy": 5, "mirror": 0}
    rig.mount(rig.mirror)
    status = j.flush()
    assert rig.seqs(rig.target) == [6, 7]
    assert status.ok
    assert status.renumbered_from is None
    assert erase(j, "after").seq == 8
    # the next run removes the old lines from the mirror too
    j.retain(oldest_restore_point=recent_point(rig))
    assert rig.seqs(rig.mirror) == [6, 7, 8]


def test_a_local_copy_from_before_the_run_is_not_delivered_again(rig: Rig) -> None:
    """The local copy comes back from a VM backup taken before the retention run."""
    j = rig.journal()
    old_and_new(rig, j)
    snapshot = rig.root / "local-snapshot"
    shutil.copytree(rig.local, snapshot)
    j.retain(oldest_restore_point=recent_point(rig))
    shutil.rmtree(rig.local)
    shutil.copytree(snapshot, rig.local)
    status = j.flush()
    assert rig.seqs(rig.target) == [6, 7]
    assert status.ok
    assert status.renumbered_from is None
    assert erase(j, "after").seq == 8


def test_a_stale_temporary_file_or_symlink_is_not_followed(rig: Rig) -> None:
    j = rig.journal()
    old_and_new(rig, j)
    outside = rig.root / "outside.txt"
    outside.write_text("untouched", encoding="ascii")
    (rig.target / "assist.jsonl.tmp").symlink_to(outside)
    j.retain(oldest_restore_point=recent_point(rig))
    assert outside.read_text(encoding="ascii") == "untouched"
    assert rig.seqs(rig.target) == [6, 7]
    assert not (rig.target / "assist.jsonl.tmp").exists()


def test_a_planted_floor_in_the_future_is_ignored(rig: Rig) -> None:
    """A cutoff later than 30 days ago never comes from a run; fresh entries still go out."""
    j = rig.journal()
    erase(j, "1")
    rig.unmount(rig.target)
    erase(j, "2")
    rig.mount(rig.target)
    future = rig.clock.now + timedelta(days=1)
    (rig.target / ".assist.retained").write_text(
        f"{future:%Y-%m-%dT%H:%M:%S}.000Z\n", encoding="ascii"
    )
    status = j.flush()
    assert rig.seqs(rig.target) == [1, 2]
    assert status.ok


@pytest.mark.parametrize("text", ["", "garbage", "2026-02-30T00:00:00.000Z", "../x"])
def test_a_damaged_floor_counts_as_none(rig: Rig, text: str) -> None:
    j = rig.journal()
    erase(j, "1")
    rig.unmount(rig.target)
    erase(j, "2")
    rig.mount(rig.target)
    (rig.local / ".assist.retained").write_text(text, encoding="ascii")
    assert j.flush().ok
    assert rig.seqs(rig.target) == [1, 2]


# --- input checks ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "error", "message"),
    [
        ({"oldest_restore_point": None}, TypeError, "datetime"),
        ({"oldest_restore_point": "2026-01-01"}, TypeError, "datetime"),
        ({"oldest_restore_point": datetime(2026, 1, 1)}, ValueError, "timezone"),
        ({"offsite_retention_days": -1}, ValueError, "offsite_retention_days"),
        ({"offsite_retention_days": 3651}, ValueError, "offsite_retention_days"),
        ({"offsite_retention_days": True}, ValueError, "offsite_retention_days"),
        ({"offsite_retention_days": 90.0}, ValueError, "offsite_retention_days"),
    ],
)
def test_retain_rejects_invalid_input(
    rig: Rig, kwargs: dict[str, object], error: type[Exception], message: str
) -> None:
    j = rig.journal()
    old_and_new(rig, j)
    args: dict[str, object] = {"oldest_restore_point": recent_point(rig), **kwargs}
    rows_before = len(rig.rows)
    with pytest.raises(error, match=message):
        j.retain(**args)  # type: ignore[arg-type]
    assert len(rig.rows) == rows_before
    assert rig.seqs(rig.target) == [1, 2, 3, 4, 5, 6, 7]


def test_restore_point_in_the_future_is_rejected(rig: Rig) -> None:
    j = rig.journal()
    old_and_new(rig, j)
    with pytest.raises(ValueError, match="future"):
        j.retain(oldest_restore_point=rig.clock.now + timedelta(days=1))
    assert rig.seqs(rig.target) == [1, 2, 3, 4, 5, 6, 7]


def test_restore_point_in_another_zone_is_compared_in_utc(rig: Rig) -> None:
    j = rig.journal()
    old_and_new(rig, j)
    point = recent_point(rig).astimezone(timezone(timedelta(hours=2)))
    assert j.retain(oldest_restore_point=point).through_seq == 5


# --- audit ---------------------------------------------------------------------------


def test_retention_writes_one_audit_row_without_content(rig: Rig) -> None:
    j = rig.journal()
    old_and_new(rig, j)
    rig.rows.clear()
    j.retain(oldest_restore_point=recent_point(rig), correlation_id=CID)
    assert len(rig.rows) == 1
    row = rig.rows[0]
    validate_event({**row, "source_seq": 1})
    prepare_row(row, 1)
    assert row["event"] == "retention_run"
    assert row["result"] == "allowed"
    assert row["correlation_id"] == CID
    assert row["object_ref"] == {"type": "erasure_journal", "id": "assist"}
    assert row["detail"] == {"count": 5, "seq": 5, "delivered": 0, "renumbered": 0}
    text = json.dumps(row)
    assert ANNA not in text
    assert KEY.subject_ref(ANNA) not in text
    assert "memory:" not in text
    assert "user_request" not in text


def test_a_run_that_removes_nothing_still_writes_its_row(rig: Rig) -> None:
    j = rig.journal()
    erase(j, "1")
    rig.rows.clear()
    j.retain(oldest_restore_point=recent_point(rig))
    assert len(rig.rows) == 1
    validate_event({**rig.rows[0], "source_seq": 1})
    assert rig.rows[0]["detail"] == {"count": 0, "delivered": 0, "renumbered": 0}
