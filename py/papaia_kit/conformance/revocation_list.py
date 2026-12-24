"""The signed revocation list the server suite puts before a server under test.

The files have the form ``papaia-lifecycle`` writes them in (core ADR 0043),
signed with a key generated for the run. The server under test reads them
through ``PAPAIA_REVOCATIONS_DIR``. A folder that holds a list the suite did not
write is refused, so that the list of an installation is never replaced.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from papaia_kit.authz import PUBLIC_KEY_FILE, REVOCATIONS_FILE, SIGNATURE_FILE

MARKER_FILE = ".papaia-kit-conformance"
# Far enough ahead that every token issued during a run is older.
_AHEAD_SECONDS = 3600


def folder_problem(directory: Path) -> str | None:
    """Why the suite does not write into ``directory``, or None."""
    if not directory.is_dir():
        return "the revocations folder is not an existing folder"
    if (directory / REVOCATIONS_FILE).exists() and not (directory / MARKER_FILE).exists():
        return (
            "the revocations folder holds a list the suite did not write; "
            "name an empty folder of the server under test"
        )
    return None


def _replace(path: Path, data: bytes) -> None:
    temporary = path.with_name(f"{path.name}.new")
    temporary.write_bytes(data)
    # The server under test runs as another user.
    temporary.chmod(0o644)
    os.replace(temporary, path)


def write_revoked(directory: Path, sub: str, *, now: int) -> None:
    """Publish a list that revokes ``sub``: the key, the list, then the signature."""
    key = Ed25519PrivateKey.generate()
    document = {
        "seq": 1,
        "issued_at": now,
        "entries": [{"sub": sub, "since": now + _AHEAD_SECONDS, "reason": "conformance"}],
    }
    data = json.dumps(document, sort_keys=True, separators=(",", ":")).encode("ascii")
    pem = key.public_key().public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
    _replace(directory / MARKER_FILE, b"written by papaia-kit conformance server\n")
    _replace(directory / PUBLIC_KEY_FILE, pem)
    _replace(directory / REVOCATIONS_FILE, data)
    _replace(directory / SIGNATURE_FILE, key.sign(data))
