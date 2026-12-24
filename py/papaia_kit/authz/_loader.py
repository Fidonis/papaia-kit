"""Loader of the signed revocation list the core mounts (core ADR 0043).

``papaia-lifecycle`` writes three files into one folder, which the core mounts
read-only into the service of a module or add-on: ``revocations.json``, its
Ed25519 signature ``revocations.json.sig`` (64 raw bytes over the exact bytes of
the list) and the public key ``revocations.pub.pem``. ``RevocationLoader.current``
is the ``revocations`` source of ``CheckChain``: it reads the folder again when
the last read is older than 15 s, takes the list only when the signature
verifies and keeps the previous one otherwise.

While the folder holds neither a list nor a signature it returns None, so step 5
of the chain is skipped: nothing is published. A list that is there and has never
verified raises ``RevocationsUnavailableError``, and the request fails.

After a restore the core signs with a new key and may count from a lower number,
so a list under another key is taken whatever its ``seq``. Under the same key a
list that has both a lower ``seq`` and an older ``issued_at`` than the applied
one is an older list put back and is not taken.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Final

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    PublicFormat,
    load_pem_public_key,
)

from papaia_kit.authz._revocation import (
    MAX_ENTRIES,
    RevocationList,
    RevocationsUnavailableError,
)

REVOCATIONS_DIR_VARIABLE: Final = "PAPAIA_REVOCATIONS_DIR"
DEFAULT_REVOCATIONS_DIR: Final = "/var/lib/papaia-security-state"
REVOCATIONS_FILE: Final = "revocations.json"
SIGNATURE_FILE: Final = "revocations.json.sig"
PUBLIC_KEY_FILE: Final = "revocations.pub.pem"
RELOAD_SECONDS: Final = 15.0
RETRY_SECONDS: Final = 1.0  # while the last read gave no list
_SIGNATURE_BYTES = 64
_MAX_KEY_BYTES = 4096
# Far above a full list of MAX_ENTRIES ordinary entries (about 10 MB with UUIDs).
_MAX_LIST_BYTES = MAX_ENTRIES * 512
_CHUNK = 1024 * 1024
# The flags beyond O_RDONLY exist only on some platforms: no link is followed, a
# named pipe in place of a file does not block, and no newline is translated.
_FLAGS = (
    os.O_RDONLY
    | getattr(os, "O_NOFOLLOW", 0)
    | getattr(os, "O_NONBLOCK", 0)
    | getattr(os, "O_CLOEXEC", 0)
    | getattr(os, "O_BINARY", 0)
)

logger = logging.getLogger("papaia_kit.authz")


class _UnusableError(ValueError):
    """Why the folder gave no list; the message names files, never their content."""


def _read(path: Path, limit: int) -> bytes:
    try:
        fd = os.open(path, _FLAGS)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise _UnusableError(f"{path.name} is not a regular file")
            chunks: list[bytes] = []
            size = 0
            while size <= limit:
                chunk = os.read(fd, min(_CHUNK, limit + 1 - size))
                if not chunk:
                    return b"".join(chunks)
                chunks.append(chunk)
                size += len(chunk)
        finally:
            os.close(fd)
    except OSError as exc:
        raise _UnusableError(f"{path.name} cannot be read ({type(exc).__name__})") from None
    raise _UnusableError(f"{path.name} is larger than expected")


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _nothing_published(directory: Path) -> bool:
    """True while ``directory`` holds neither a list nor a signature.

    The publisher writes the key, the list, then the signature, so a key alone is
    the first publication under way. Whatever else keeps the two files from being
    looked at (no access, a folder that is none) counts as a list that is there.
    """
    if directory.exists() and not directory.is_dir():
        return False
    for name in (REVOCATIONS_FILE, SIGNATURE_FILE):
        try:
            os.lstat(directory / name)
        except FileNotFoundError:
            continue
        except OSError:
            return False
        return False
    return True


def _load(directory: Path) -> tuple[RevocationList, bytes]:
    """The list of ``directory`` whose signature verifies, and the key that verified it."""
    pem = _read(directory / PUBLIC_KEY_FILE, _MAX_KEY_BYTES)
    signature = _read(directory / SIGNATURE_FILE, _SIGNATURE_BYTES)
    data = _read(directory / REVOCATIONS_FILE, _MAX_LIST_BYTES)
    try:
        key = load_pem_public_key(pem)
    except (ValueError, UnsupportedAlgorithm):
        raise _UnusableError(f"{PUBLIC_KEY_FILE} is no PEM public key") from None
    if not isinstance(key, Ed25519PublicKey):
        raise _UnusableError(f"{PUBLIC_KEY_FILE} is no Ed25519 key")
    try:
        key.verify(signature, data)
    except InvalidSignature:
        raise _UnusableError("the signature does not verify") from None
    try:
        document = json.loads(data.decode("utf-8"), object_pairs_hook=_unique)
        listed = RevocationList.from_dict(document)
    except (ValueError, RecursionError):
        raise _UnusableError(f"{REVOCATIONS_FILE} is no revocation list") from None
    return listed, key.public_bytes(Encoding.Raw, PublicFormat.Raw)


class RevocationLoader:
    """The revocation list of one folder; pass ``current`` as ``revocations``.

    Safe to call from several threads. ``reload_seconds`` is the age a read may
    reach before the next call reads again, ``retry_seconds`` the shorter pause
    after a read that gave no list.
    """

    def __init__(
        self,
        directory: Path | str,
        *,
        reload_seconds: float = RELOAD_SECONDS,
        retry_seconds: float = RETRY_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.directory = Path(directory)
        self._reload_seconds = reload_seconds
        self._retry_seconds = retry_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._list: RevocationList | None = None
        self._key = b""  # the key the applied list verified with
        self._published = False  # without an applied list: there is one that must verify
        self._problem: str | None = None
        self._due: float | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> RevocationLoader:
        """The folder of ``PAPAIA_REVOCATIONS_DIR``, unset or empty the core's mount path."""
        environ = os.environ if environ is None else environ
        return cls(environ.get(REVOCATIONS_DIR_VARIABLE) or DEFAULT_REVOCATIONS_DIR)

    def current(self) -> RevocationList | None:
        """The last list that verified, read again when due.

        None while nothing is published. Raises ``RevocationsUnavailableError``
        while a list is there and none has verified.
        """
        # Held across the read: requests arriving together after an idle time
        # wait for the fresh list instead of being checked against the old one.
        with self._lock:
            if self._due is None or self._clock() >= self._due:
                self._refresh()
            if self._list is None and self._published:
                raise RevocationsUnavailableError(self._problem)
            return self._list

    @property
    def problem(self) -> str | None:
        """Why the last read gave no list to apply, None after a good one."""
        return self._problem

    def _refresh(self) -> None:
        problem: str | None = None
        try:
            listed, key = _load(self.directory)
        except _UnusableError as exc:
            problem = str(exc)
            self._published = not _nothing_published(self.directory)
        else:
            if (
                self._list is not None
                and key == self._key
                and listed.seq < self._list.seq
                and listed.issued_at < self._list.issued_at
            ):
                problem = "the list is older than the one applied"
            else:
                self._list, self._key = listed, key
        if problem != self._problem:
            if problem is None:
                logger.info("revocation list verified again")
            else:
                logger.warning("revocation list not read: %s", problem)
        self._problem = problem
        wait = self._reload_seconds if problem is None else self._retry_seconds
        self._due = self._clock() + wait
