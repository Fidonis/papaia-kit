"""Platform halt guard (``papaia_kit.halt``): vectors, fail-closed reads, refusal, poll."""

from __future__ import annotations

import errno
import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from papaia_kit.audit import validate_event
from papaia_kit.authz import Effect, IdentityKind, Principal, Request
from papaia_kit.conformance import KitHaltDriver, run_halt_suite
from papaia_kit.errors import build_envelope
from papaia_kit.halt import (
    DIR_VARIABLE,
    EFFECTS,
    HALT_FILE,
    HALTED_CODE,
    HALTED_STATUS,
    MAX_FILE_BYTES,
    POLL_SECONDS,
    WRITE_LOCK_FILE,
    Action,
    HaltGuard,
    HaltState,
    PlatformHalted,
    parse,
    read,
    write_lock_active,
)
from tests.conftest import REPO_ROOT

VECTORS = REPO_ROOT / "contract" / "vectors" / "halt.json"
NOW = 1_790_000_000
CID = "c0a8-4e2f-91"


def document(active: bool, **fields: Any) -> bytes:
    doc = {"active": active, "by": "host:ops", "reason": "incident 42", "since": NOW, **fields}
    return json.dumps(doc).encode()


def put(folder: Path, data: bytes) -> Path:
    """Replace the halt file the way the host command does: temporary file, then rename."""
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / ".halt.tmp"
    temporary.write_bytes(data)
    os.replace(temporary, folder / HALT_FILE)
    return folder / HALT_FILE


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def principal() -> Principal:
    return Principal(
        sub="0b7c6a52-6a8e-4c1e-9b3a-2f7d4c1e9a10",
        person_id="0b7c6a52-6a8e-4c1e-9b3a-2f7d4c1e9a10",
        identity_kind=IdentityKind.PERSON,
        azp="papaia-studio",
        audience="mcp-paperless",
        roles=frozenset({"paperless-user"}),
        issued_at=NOW - 30,
        expires_at=NOW + 270,
        origin_azp="papaia-studio",
        origin_source="azp",
        origin_asserted_by=None,
        correlation_id=CID,
        auth_time=NOW - 600,
        checked_at=NOW,
    )


def request(effect: Effect = Effect.WRITE) -> Request:
    return Request(
        catalog_id="paperless.documents",
        operation="add_note",
        effect=effect,
        roles=frozenset({"paperless-user"}),
        correlation_id=CID,
    )


# --- shared vectors -------------------------------------------------------------


def test_vectors_cover_every_state_the_ticket_names() -> None:
    data = json.loads(VECTORS.read_text(encoding="utf-8"))
    assert data["format"] == "papaia.vectors.halt/1"
    names = " ".join(step["name"] for step in data["steps"])
    for state in ("halted", "released", "corrupt", "unreadable", "stale", "missing but expected"):
        assert state in names, state


def test_kit_guard_passes_every_vector(tmp_path: Path) -> None:
    result = run_halt_suite(KitHaltDriver, workdir=tmp_path)
    assert result.ok, [(c.name, c.failures) for c in result.cases if not c.ok]


# --- reading --------------------------------------------------------------------


def test_parse_accepts_exactly_the_four_fields() -> None:
    assert parse(document(True)) == HaltState(True, NOW)
    assert parse(document(False)) == HaltState(False, NOW)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"null",
        b"{",
        b'{"active": true, "active": false, "by": "a", "reason": "", "since": 1}',
        document(False, extra=1),
        document(False, since=2**63),
        b"\xff\xfe",
        document(False) + b" " * MAX_FILE_BYTES,
    ],
)
def test_parse_fails_closed_with_a_problem_that_never_quotes_the_file(data: bytes) -> None:
    state = parse(data)
    assert state.active
    assert state.problem
    assert "incident" not in state.problem
    assert "host:ops" not in state.problem


def test_read_no_file_in_an_existing_folder_is_no_halt(tmp_path: Path) -> None:
    assert read(tmp_path / HALT_FILE) == HaltState(False)


def test_read_missing_folder_is_a_halt(tmp_path: Path) -> None:
    state = read(tmp_path / "not-mounted" / HALT_FILE)
    assert state.active
    assert state.problem == "halt folder missing"


def test_read_missing_file_that_is_expected_is_a_halt(tmp_path: Path) -> None:
    state = read(tmp_path / HALT_FILE, expected=True)
    assert state.active
    assert state.problem == "halt file missing"


def test_read_unreadable_file_is_a_halt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    put(tmp_path, document(False))

    def refuse(*_args: object, **_kwargs: object) -> int:
        raise PermissionError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(os, "open", refuse)
    state = read(tmp_path / HALT_FILE)
    assert state == HaltState(True, problem="unreadable (PermissionError)")


def test_read_a_named_pipe_does_not_block(tmp_path: Path) -> None:
    os.mkfifo(tmp_path / HALT_FILE)
    started = time.monotonic()
    state = read(tmp_path / HALT_FILE)
    assert time.monotonic() - started < 1.0
    assert state == HaltState(True, problem="not a regular file")


# --- the guard ------------------------------------------------------------------


def test_guard_only_reads_the_folder(tmp_path: Path) -> None:
    put(tmp_path, document(True))
    before = sorted((p.name, p.stat().st_mtime_ns) for p in tmp_path.iterdir())
    guard = HaltGuard(tmp_path)
    for _ in range(3):
        assert guard.halted()
        guard.poll()
    assert sorted((p.name, p.stat().st_mtime_ns) for p in tmp_path.iterdir()) == before


def test_guard_parses_again_only_when_the_file_changed_or_the_poll_is_due(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    put(tmp_path, document(False))
    clock = Clock()
    guard = HaltGuard(tmp_path, clock=clock)
    reads: list[Path] = []
    real_read = read

    def counting(path: Path, *, expected: bool = False) -> HaltState:
        reads.append(path)
        return real_read(path, expected=expected)

    monkeypatch.setattr("papaia_kit.halt.read", counting)
    assert not guard.halted()
    assert not guard.halted()
    assert len(reads) == 1
    clock.now += POLL_SECONDS
    assert not guard.halted()
    assert len(reads) == 2
    put(tmp_path, document(True))
    assert guard.halted()
    assert len(reads) == 3


def test_guard_sees_a_halt_before_the_next_action_without_waiting(tmp_path: Path) -> None:
    put(tmp_path, document(False))
    guard = HaltGuard(tmp_path, clock=Clock())
    assert not guard.halted()
    put(tmp_path, document(True))
    assert guard.halted()


def test_guard_treats_a_file_that_disappears_as_a_halt(tmp_path: Path) -> None:
    path = put(tmp_path, document(False))
    guard = HaltGuard(tmp_path)
    assert not guard.halted()
    path.unlink()
    state = guard.check()
    assert state.active
    assert state.problem == "halt file missing"


def test_guard_without_a_folder_never_halts() -> None:
    guard = HaltGuard(None)
    assert not guard.enabled
    assert guard.check() == HaltState(False)
    guard.require(Action.MODEL, correlation_id=CID)


def test_guard_rejects_a_relative_folder() -> None:
    with pytest.raises(ValueError, match="absolute"):
        HaltGuard(Path("state"))


def test_from_env(tmp_path: Path) -> None:
    assert HaltGuard.from_env({DIR_VARIABLE: str(tmp_path)}).enabled
    assert not HaltGuard.from_env({}).enabled
    assert not HaltGuard.from_env({DIR_VARIABLE: ""}).enabled
    with pytest.raises(ValueError, match=DIR_VARIABLE):
        HaltGuard.from_env({"PAPAIA_MODE": "suite"})
    with pytest.raises(ValueError, match="absolute"):
        HaltGuard.from_env({DIR_VARIABLE: "state"})


def test_on_change_reports_each_transition_once(tmp_path: Path) -> None:
    seen: list[bool] = []
    put(tmp_path, document(False))
    guard = HaltGuard(tmp_path, on_change=lambda state: seen.append(state.active))
    guard.check()
    put(tmp_path, document(True))
    guard.check()
    guard.check()
    put(tmp_path, document(False))
    guard.poll()
    assert seen == [True, False]


def test_a_failing_listener_does_not_open_the_guard(tmp_path: Path) -> None:
    def broken(_state: HaltState) -> None:
        raise RuntimeError("listener failed")

    put(tmp_path, document(False))
    guard = HaltGuard(tmp_path, on_change=broken)
    assert not guard.halted()
    put(tmp_path, document(True))
    assert guard.halted()


# --- refusal and audit row ------------------------------------------------------


def test_actions_and_effects() -> None:
    assert {a.value for a in Action} == {"write", "send", "delete", "model", "step", "delivery"}
    assert {a.value for a in EFFECTS} == {"write", "send", "delete"}


def test_halted_code_is_a_kit_code_of_class_upstream_unavailable() -> None:
    envelope = build_envelope(HALTED_CODE, correlation_id=CID, status=HALTED_STATUS)
    assert envelope.code == HALTED_CODE
    assert envelope.error_class.value == "upstream_unavailable"
    assert envelope.retryable
    assert HALTED_STATUS == 503


@pytest.mark.parametrize("effect", [Effect.WRITE, Effect.SEND, Effect.DELETE])
def test_refused_effect_writes_one_audit_row(tmp_path: Path, effect: Effect) -> None:
    put(tmp_path, document(True))
    rows: list[dict[str, Any]] = []
    guard = HaltGuard(tmp_path, audit=rows.append, writer="mcp-paperless", clock=Clock())
    with pytest.raises(PlatformHalted) as raised:
        guard.require(
            Action(effect.value), correlation_id=CID, principal=principal(), request=request(effect)
        )
    refused = raised.value
    assert refused.status == HALTED_STATUS
    assert refused.envelope.code == HALTED_CODE
    assert refused.envelope.correlation_id == CID
    assert rows == [refused.audit_row]
    row = refused.audit_row
    assert row is not None
    assert row["result"] == "denied"
    assert row["event"] == "operation"
    assert row["effect"] == effect.value
    assert row["error_code"] == HALTED_CODE
    assert row["correlation_id"] == CID
    assert row["writer"] == "mcp-paperless"
    validate_event({**row, "source_seq": 1})  # the writer adds source_seq
    assert "incident" not in json.dumps(row)


@pytest.mark.parametrize("action", [Action.MODEL, Action.STEP, Action.DELIVERY])
def test_refused_other_action_has_no_audit_row(tmp_path: Path, action: Action) -> None:
    put(tmp_path, document(True))
    rows: list[dict[str, Any]] = []
    guard = HaltGuard(tmp_path, audit=rows.append, writer="mcp-paperless")
    with pytest.raises(PlatformHalted) as raised:
        guard.require(action, correlation_id=CID)
    assert raised.value.audit_row is None
    assert raised.value.action is action
    assert rows == []


def test_allowed_action_writes_nothing(tmp_path: Path) -> None:
    put(tmp_path, document(False))
    rows: list[dict[str, Any]] = []
    guard = HaltGuard(tmp_path, audit=rows.append, writer="mcp-paperless")
    guard.require(Action.WRITE, correlation_id=CID, principal=principal(), request=request())
    guard.require(Action.MODEL, correlation_id=CID)
    assert rows == []


def test_effect_without_audit_context_is_a_usage_error(tmp_path: Path) -> None:
    put(tmp_path, document(False))
    rows: list[dict[str, Any]] = []
    guard = HaltGuard(tmp_path, audit=rows.append, writer="mcp-paperless")
    with pytest.raises(ValueError, match="principal"):
        guard.require(Action.WRITE, correlation_id=CID)
    with pytest.raises(ValueError, match="effect"):
        guard.require(
            Action.DELETE, correlation_id=CID, principal=principal(), request=request(Effect.WRITE)
        )
    unaudited = HaltGuard(tmp_path)
    with pytest.raises(ValueError, match="audit"):
        unaudited.require(
            Action.WRITE, correlation_id=CID, principal=principal(), request=request()
        )
    with pytest.raises(ValueError, match="action"):
        guard.require("read", correlation_id=CID)  # type: ignore[arg-type]


def test_failing_audit_sink_still_refuses(tmp_path: Path) -> None:
    put(tmp_path, document(True))

    def broken(_row: dict[str, Any]) -> None:
        raise OSError("outbox unavailable")

    guard = HaltGuard(tmp_path, audit=broken, writer="mcp-paperless")
    with pytest.raises(OSError, match="outbox"):
        guard.require(Action.WRITE, correlation_id=CID, principal=principal(), request=request())


# --- poll -----------------------------------------------------------------------


def test_poll_picks_up_a_change_within_five_seconds(tmp_path: Path) -> None:
    put(tmp_path, document(False))
    changed = threading.Event()
    guard = HaltGuard(tmp_path, on_change=lambda state: changed.set() if state.active else None)
    poller = guard.start_polling()
    try:
        assert not guard.halted()
        time.sleep(0.2)  # the poller has taken its first look
        put(tmp_path, document(True))
        started = time.monotonic()
        assert changed.wait(POLL_SECONDS + 0.5)
        assert time.monotonic() - started <= POLL_SECONDS + 0.5
    finally:
        poller.stop()
    assert not poller.is_alive()


def test_poll_interval_is_at_most_five_seconds(tmp_path: Path) -> None:
    guard = HaltGuard(tmp_path)
    with pytest.raises(ValueError, match="interval"):
        guard.start_polling(POLL_SECONDS + 1)
    with pytest.raises(ValueError, match="interval"):
        guard.start_polling(0)


# --- the write lock of a platform update ------------------------------------------

# As the core's papaia-ctl upgrade writes it (lib/upgrade_stages.py, _set_lock).
LOCK = {
    "schema": "papaia.write-lock/1",
    "active": True,
    "since": 1_790_000_000,
    "upgrade_id": "0b9a4c0e-8d47-4b0a-9a51-1f2c3d4e5f60",
    "from": "1.8.0",
    "to": "1.10.0",
    "message": "The installation is being updated. Your change was not saved. "
    "Please try again once the update has finished.",
}


def put_lock(folder: Path, document: object) -> None:
    (folder / WRITE_LOCK_FILE).write_text(json.dumps(document, sort_keys=True, indent=1) + "\n")


def test_write_lock_as_the_core_writes_it(tmp_path: Path) -> None:
    assert write_lock_active(tmp_path) is False  # no file: no lock
    put_lock(tmp_path, LOCK)
    assert write_lock_active(tmp_path) is True
    put_lock(tmp_path, {**LOCK, "active": False})
    assert write_lock_active(tmp_path) is False
    (tmp_path / WRITE_LOCK_FILE).unlink()  # the finish stage removes it
    assert write_lock_active(tmp_path) is False


@pytest.mark.parametrize(
    "content",
    [
        b"",
        b"not json",
        b"\xff\xfe",
        b"[]",
        json.dumps({**LOCK, "active": False, "extra": 1}).encode(),
        json.dumps({k: v for k, v in LOCK.items() if k != "message"} | {"active": False}).encode(),
        json.dumps({**LOCK, "active": False, "schema": "papaia.write-lock/2"}).encode(),
        json.dumps({**LOCK, "active": "false"}).encode(),
        json.dumps({**LOCK, "active": False, "message": "x" * 70_000}).encode(),
    ],
)
def test_write_lock_that_cannot_be_used_counts_as_on(tmp_path: Path, content: bytes) -> None:
    (tmp_path / WRITE_LOCK_FILE).write_bytes(content)
    assert write_lock_active(tmp_path) is True


def test_write_lock_fails_closed_on_the_file_system(tmp_path: Path) -> None:
    assert write_lock_active(tmp_path / "not-mounted") is True
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({**LOCK, "active": False}))
    (tmp_path / WRITE_LOCK_FILE).symlink_to(target)
    assert write_lock_active(tmp_path) is True
    (tmp_path / WRITE_LOCK_FILE).unlink()
    (tmp_path / WRITE_LOCK_FILE).mkdir()
    assert write_lock_active(tmp_path) is True
    (tmp_path / WRITE_LOCK_FILE).rmdir()
    os.mkfifo(tmp_path / WRITE_LOCK_FILE)
    assert write_lock_active(tmp_path) is True  # without blocking
