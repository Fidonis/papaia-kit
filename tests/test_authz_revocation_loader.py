"""The loader of the signed revocation list (core ADR 0043, authz.md "Revocation list").

The files are written here as ``papaia-lifecycle`` writes them: compact JSON
with sorted keys, an Ed25519 signature over those bytes and the public key.
"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.asymmetric.rsa import generate_private_key
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from papaia_kit.authz import (
    DEFAULT_REVOCATIONS_DIR,
    PUBLIC_KEY_FILE,
    REVOCATIONS_DIR_VARIABLE,
    REVOCATIONS_FILE,
    SIGNATURE_FILE,
    RevocationList,
    RevocationLoader,
    RevocationState,
    RevocationStatus,
    RevocationsUnavailableError,
)

NOW = 1_800_000_000


class Clock:
    def __init__(self) -> None:
        self.value = 1000.0

    def __call__(self) -> float:
        return self.value


def listing(seq: int = 1, *subs: str, **extra: Any) -> dict[str, Any]:
    return {
        "seq": seq,
        "issued_at": NOW,
        "entries": [{"sub": s, "since": NOW, "reason": "deactivated"} for s in subs],
        **extra,
    }


def public_pem(key: Any) -> bytes:
    return bytes(key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo))


def publish(
    folder: Path,
    document: Any,
    signer: Ed25519PrivateKey | None = None,
    *,
    data: bytes | None = None,
) -> None:
    signer = signer or Ed25519PrivateKey.generate()
    if data is None:
        data = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("ascii")
    (folder / PUBLIC_KEY_FILE).write_bytes(public_pem(signer))
    (folder / REVOCATIONS_FILE).write_bytes(data)
    (folder / SIGNATURE_FILE).write_bytes(signer.sign(data))


def loader(folder: Path, clock: Clock) -> RevocationLoader:
    return RevocationLoader(folder, clock=clock)


def seq(current: RevocationList | None) -> int | None:
    return None if current is None else current.seq


def test_a_verified_list_is_loaded(tmp_path: Path) -> None:
    publish(tmp_path, listing(7, "kit-anna", global_since=5))
    source = loader(tmp_path, Clock())
    current = source.current()
    assert current is not None
    assert (current.seq, current.issued_at, current.global_since) == (7, NOW, 5)
    assert current.revoked("kit-anna", NOW - 1)
    assert not current.revoked("kit-ben", NOW - 1)
    assert source.problem is None


@pytest.mark.parametrize("name", ["empty", "missing", "key only"])
def test_no_list_yet_gives_none(tmp_path: Path, name: str) -> None:
    folder = tmp_path / name
    if name != "missing":
        folder.mkdir()
    if name == "key only":
        # The publisher writes the key first.
        (folder / PUBLIC_KEY_FILE).write_bytes(public_pem(Ed25519PrivateKey.generate()))
    source = loader(folder, Clock())
    assert source.current() is None
    missing = SIGNATURE_FILE if name == "key only" else PUBLIC_KEY_FILE
    assert source.problem is not None
    assert missing in source.problem


def test_the_list_is_read_again_after_15_seconds_not_before(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    clock = Clock()
    publish(tmp_path, listing(1), key)
    source = loader(tmp_path, clock)
    assert seq(source.current()) == 1
    publish(tmp_path, listing(2, "kit-anna"), key)
    clock.value += 14.9
    assert seq(source.current()) == 1
    clock.value += 0.1
    assert seq(source.current()) == 2


def test_a_folder_without_a_list_is_read_again_after_a_second(tmp_path: Path) -> None:
    clock = Clock()
    source = loader(tmp_path, clock)
    assert source.current() is None
    publish(tmp_path, listing(3))
    clock.value += 0.9
    assert source.current() is None
    clock.value += 0.1
    assert seq(source.current()) == 3


def _stale_signature(folder: Path) -> None:
    """The list of the next issue is written, its signature not yet."""
    (folder / REVOCATIONS_FILE).write_bytes(json.dumps(listing(2)).encode())


def _garbled_key(folder: Path) -> None:
    (folder / PUBLIC_KEY_FILE).write_bytes(b"not a key")


def _rsa_key(folder: Path) -> None:
    key = generate_private_key(public_exponent=65537, key_size=2048)
    (folder / PUBLIC_KEY_FILE).write_bytes(public_pem(key))


def _short_signature(folder: Path) -> None:
    (folder / SIGNATURE_FILE).write_bytes(b"\x00" * 63)


def _long_signature(folder: Path) -> None:
    (folder / SIGNATURE_FILE).write_bytes(b"\x00" * 65)


def _no_signature(folder: Path) -> None:
    (folder / SIGNATURE_FILE).unlink()


def _signed_garbage(folder: Path) -> None:
    publish(folder, None, data=b"not JSON")


def _signed_wrong_shape(folder: Path) -> None:
    publish(folder, {**listing(2), "comment": "x"})


def _signed_duplicate_key(folder: Path) -> None:
    publish(folder, None, data=b'{"seq":2,"seq":3,"issued_at":1,"entries":[]}')


def _directory_in_place_of_the_list(folder: Path) -> None:
    (folder / REVOCATIONS_FILE).unlink()
    (folder / REVOCATIONS_FILE).mkdir()


@pytest.mark.parametrize(
    "damage",
    [
        _stale_signature,
        _garbled_key,
        _rsa_key,
        _short_signature,
        _long_signature,
        _no_signature,
        _signed_garbage,
        _signed_wrong_shape,
        _signed_duplicate_key,
        _directory_in_place_of_the_list,
    ],
)
def test_an_unusable_folder_keeps_the_previous_list(tmp_path: Path, damage: Any) -> None:
    clock = Clock()
    publish(tmp_path, listing(1, "kit-anna"))
    source = loader(tmp_path, clock)
    first = source.current()
    assert first is not None
    damage(tmp_path)
    clock.value += 15
    assert source.current() is first
    assert source.problem is not None


def _no_public_key(folder: Path) -> None:
    (folder / PUBLIC_KEY_FILE).unlink()


def _no_list(folder: Path) -> None:
    (folder / REVOCATIONS_FILE).unlink()


def _dangling_links(folder: Path) -> None:
    for name in (REVOCATIONS_FILE, SIGNATURE_FILE):
        (folder / name).unlink()
        (folder / name).symlink_to(folder / "nowhere")


@pytest.mark.parametrize(
    "damage",
    [
        _stale_signature,
        _garbled_key,
        _rsa_key,
        _short_signature,
        _long_signature,
        _no_signature,
        _signed_garbage,
        _signed_wrong_shape,
        _signed_duplicate_key,
        _directory_in_place_of_the_list,
        _no_public_key,
        _no_list,
        pytest.param(
            _dangling_links,
            marks=pytest.mark.skipif(os.name == "nt", reason="needs symbolic links"),
        ),
    ],
)
def test_a_published_list_that_never_verified_is_refused(tmp_path: Path, damage: Any) -> None:
    clock = Clock()
    key = Ed25519PrivateKey.generate()
    publish(tmp_path, listing(1), key)
    damage(tmp_path)
    source = loader(tmp_path, clock)
    for _ in range(2):  # also between two reads
        with pytest.raises(RevocationsUnavailableError):
            source.current()
    assert source.problem is not None


def test_the_first_good_read_ends_the_refusal(tmp_path: Path) -> None:
    clock = Clock()
    key = Ed25519PrivateKey.generate()
    publish(tmp_path, listing(1), key)
    _stale_signature(tmp_path)
    source = loader(tmp_path, clock)
    with pytest.raises(RevocationsUnavailableError):
        source.current()
    publish(tmp_path, listing(2), key)
    clock.value += 1
    assert seq(source.current()) == 2


@pytest.mark.skipif(os.name == "nt", reason="Windows reports a file as folder as absent")
def test_a_folder_that_is_a_file_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "file"
    folder.write_text("x")
    with pytest.raises(RevocationsUnavailableError):
        loader(folder, Clock()).current()


needs_permissions = pytest.mark.skipif(
    os.name == "nt" or os.geteuid() == 0, reason="needs a user that permissions stop"
)


@needs_permissions
def test_a_folder_that_cannot_be_reached_is_refused(tmp_path: Path) -> None:
    parent = tmp_path / "parent"
    (parent / "mounted").mkdir(parents=True)
    parent.chmod(0o000)
    try:
        with pytest.raises(RevocationsUnavailableError):
            loader(parent / "mounted", Clock()).current()
    finally:
        parent.chmod(0o755)


@needs_permissions
def test_a_folder_that_can_no_longer_be_reached_keeps_the_list(tmp_path: Path) -> None:
    parent = tmp_path / "parent"
    (parent / "mounted").mkdir(parents=True)
    clock = Clock()
    publish(parent / "mounted", listing(1, "kit-anna"))
    source = loader(parent / "mounted", clock)
    first = source.current()
    parent.chmod(0o000)
    try:
        clock.value += 15
        assert source.current() is first
        assert source.problem is not None
    finally:
        parent.chmod(0o755)


def test_an_older_list_under_the_same_key_is_not_taken(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    clock = Clock()
    publish(tmp_path, listing(9, "kit-anna"), key)
    source = loader(tmp_path, clock)
    first = source.current()
    publish(tmp_path, {**listing(8), "issued_at": NOW - 60}, key)
    clock.value += 15
    assert source.current() is first
    assert source.problem is not None


@pytest.mark.parametrize(("number", "issued_at"), [(1, NOW + 60), (10, NOW - 60)])
def test_a_list_that_is_older_by_only_one_of_the_two_is_taken(
    tmp_path: Path, number: int, issued_at: int
) -> None:
    """A lost state counts anew under the old key; a clock may be set back."""
    key = Ed25519PrivateKey.generate()
    clock = Clock()
    publish(tmp_path, listing(9), key)
    source = loader(tmp_path, clock)
    assert seq(source.current()) == 9
    publish(tmp_path, {**listing(number), "issued_at": issued_at}, key)
    clock.value += 15
    assert seq(source.current()) == number


def test_a_new_key_and_an_older_list_are_taken(tmp_path: Path) -> None:
    """After a restore the core signs with a new key and may count from a lower number."""
    clock = Clock()
    publish(tmp_path, listing(900, "kit-anna"))
    source = loader(tmp_path, clock)
    assert seq(source.current()) == 900
    publish(tmp_path, {**listing(4), "issued_at": NOW - 60})
    clock.value += 15
    assert seq(source.current()) == 4


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="needs O_NOFOLLOW")
def test_a_link_is_not_followed(tmp_path: Path) -> None:
    folder, elsewhere = tmp_path / "mounted", tmp_path / "elsewhere"
    folder.mkdir()
    elsewhere.mkdir()
    publish(elsewhere, listing(1))
    for name in (PUBLIC_KEY_FILE, REVOCATIONS_FILE, SIGNATURE_FILE):
        (folder / name).symlink_to(elsewhere / name)
    with pytest.raises(RevocationsUnavailableError):
        loader(folder, Clock()).current()


def test_a_change_of_state_is_logged_once(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    clock = Clock()
    source = loader(tmp_path, clock)
    with caplog.at_level("INFO", logger="papaia_kit.authz"):
        for _ in range(3):
            source.current()
            clock.value += 1
        publish(tmp_path, listing(1))
        source.current()
    assert [r.levelname for r in caplog.records] == ["WARNING", "INFO"]


def test_concurrent_callers_see_the_same_list(tmp_path: Path) -> None:
    publish(tmp_path, listing(5))
    source = RevocationLoader(tmp_path)
    seen: list[int | None] = []

    def read() -> None:
        seen.append(seq(source.current()))

    threads = [threading.Thread(target=read) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert seen == [5] * 8


def test_the_folder_comes_from_the_variable(tmp_path: Path) -> None:
    named = RevocationLoader.from_env({REVOCATIONS_DIR_VARIABLE: str(tmp_path)})
    assert named.directory == tmp_path
    for environ in ({}, {REVOCATIONS_DIR_VARIABLE: ""}):
        assert RevocationLoader.from_env(environ).directory == Path(DEFAULT_REVOCATIONS_DIR)


def test_the_gauge_reports_the_age_of_the_applied_list() -> None:
    status = RevocationStatus(RevocationState.LOADED, seq=1, issued_at=NOW, age_seconds=4.5)
    assert status.metrics().splitlines()[-1] == "revocations_age_seconds 4.500"
    assert "# TYPE revocations_age_seconds gauge" in status.metrics()
    for state in (RevocationState.NOT_LOADED, RevocationState.DISABLED):
        assert RevocationStatus(state).metrics() == ""
