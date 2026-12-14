"""Event delivery between modules: the envelope, its signature and the receiver's check.

A provider sends each event as CloudEvents 1.0 in structured JSON mode
(``application/cloudevents+json``) with the headers of Standard Webhooks:
``webhook-id`` (the event's ``id``), ``webhook-timestamp`` (Unix seconds) and
``webhook-signature`` (``v1,<base64 HMAC-SHA256>``; several are separated by
spaces). The signed content is ``<webhook-id>.<webhook-timestamp>.<body>``, keyed
with the base64-decoded secret the core renders into the bundles of both sides.
Delivery is at least once; the receiver drops a repeated ``id``. See
``contract/events.md``; the shared test vectors are ``testing/vectors/events.v1.json``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import time
import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any

__all__ = [
    "CONTENT_TYPE",
    "ID_HEADER",
    "SIGNATURE_HEADER",
    "SPEC_VERSION",
    "TIMESTAMP_HEADER",
    "TOLERANCE",
    "EventSignatureError",
    "cloud_event",
    "event_type",
    "headers",
    "sign",
    "verify",
]

ID_HEADER = "webhook-id"
TIMESTAMP_HEADER = "webhook-timestamp"
SIGNATURE_HEADER = "webhook-signature"
CONTENT_TYPE = "application/cloudevents+json"
SPEC_VERSION = "1.0"
# Seconds a receiver accepts between webhook-timestamp and its own clock, both ways.
TOLERANCE = 300

# Standard Webhooks writes keys as `whsec_<base64>`; the core writes the base64 alone.
_STANDARD_PREFIX = "whsec_"
_MIN_KEY_BYTES, _MAX_KEY_BYTES = 24, 64
_VERSION = "v1"
# A message id: printable ASCII without spaces, as the header carries it.
_ID = re.compile(r"[!-~]{1,255}")
# Unix seconds, ASCII digits only (str.isdigit also takes other scripts' digits).
_STAMP = re.compile(r"[0-9]{1,12}")
# The patterns of exposes.v1: an event name is dotted lower case with at least two
# segments (at most 128 characters), an entry id a CatalogId. The helpers must accept
# every value the schema accepts, or a valid manifest could not send its event.
_NAME = re.compile(r"(?=.{1,128}$)[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+")
_ENTRY = re.compile(r"[a-z0-9][a-z0-9._-]{0,127}")


class EventSignatureError(ValueError):
    """A secret, message id or timestamp that cannot sign an event."""


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def _is_bytes(value: object) -> bool:
    return isinstance(value, bytes | bytearray)


def _key(secret_b64: object) -> bytes:
    if not isinstance(secret_b64, str):
        raise EventSignatureError("the event secret must be a base64 string")
    text = secret_b64.strip()
    if text.startswith(_STANDARD_PREFIX):
        text = text[len(_STANDARD_PREFIX) :]
    try:
        key = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise EventSignatureError("the event secret is not base64") from None
    if not _MIN_KEY_BYTES <= len(key) <= _MAX_KEY_BYTES:
        raise EventSignatureError(
            f"the event secret must decode to {_MIN_KEY_BYTES} to {_MAX_KEY_BYTES} bytes"
        )
    return key


def _whole_seconds(value: object) -> bool:
    return type(value) is int and 0 <= value < 10**12


def _content(msg_id: str, timestamp: int, body: bytes) -> bytes:
    return f"{msg_id}.{timestamp}.".encode("ascii") + body


def _digest(key: bytes, content: bytes) -> str:
    return base64.b64encode(hmac.new(key, content, hashlib.sha256).digest()).decode("ascii")


def sign(secret_b64: str, msg_id: str, timestamp: int, body: bytes) -> str:
    """The value of ``webhook-signature`` for one delivery: ``v1,<base64>``.

    ``body`` is the exact request body (bytes); the receiver checks those bytes,
    so serialize once and send what was signed.
    """
    if not _valid_id(msg_id):
        raise EventSignatureError("the message id must be 1 to 255 printable ASCII characters")
    if not _whole_seconds(timestamp):
        raise EventSignatureError("the timestamp must be whole Unix seconds")
    if not _is_bytes(body):
        raise EventSignatureError("the body must be bytes")
    return f"{_VERSION},{_digest(_key(secret_b64), _content(msg_id, timestamp, bytes(body)))}"


def headers(
    secret_b64: str, msg_id: str, body: bytes, *, timestamp: int | None = None
) -> dict[str, str]:
    """The request headers of one delivery: id, timestamp (now by default), signature
    and the content type of a structured CloudEvent. A retry of the same event keeps
    ``msg_id`` and signs again with the time of the new attempt."""
    stamp = int(time.time()) if timestamp is None else timestamp
    return {
        ID_HEADER: msg_id,
        TIMESTAMP_HEADER: str(stamp),
        SIGNATURE_HEADER: sign(secret_b64, msg_id, stamp, body),
        "content-type": CONTENT_TYPE,
    }


def verify(
    secrets_b64: Iterable[str],
    request_headers: Mapping[str, str],
    body: bytes,
    *,
    tolerance: int = TOLERANCE,
    now: float | None = None,
) -> bool:
    """Whether ``body`` came with a valid signature of one of ``secrets_b64``.

    ``secrets_b64`` holds the current secret and, while a rotation's window is open,
    the previous one; a secret that cannot be used is skipped. Header names are
    compared without regard to case. The timestamp may differ from ``now`` (the
    receiver's clock) by at most ``tolerance`` seconds either way. Only ``v1``
    signatures count; others in the header are ignored. The receiver answers a
    false result with 401 and runs nothing.
    """
    if isinstance(secrets_b64, str):
        raise TypeError("secrets_b64 is a list of secrets, not one secret")
    parsed = _signed_parts(request_headers)
    if parsed is None or not _is_bytes(body):
        return False
    msg_id, timestamp, given = parsed
    clock = time.time() if now is None else now
    if abs(clock - timestamp) > tolerance:
        return False
    content = _content(msg_id, timestamp, bytes(body))
    for secret in secrets_b64:
        try:
            key = _key(secret)
        except EventSignatureError:
            continue
        expected = _digest(key, content).encode("ascii")
        if any(hmac.compare_digest(expected, candidate) for candidate in given):
            return True
    return False


def _signed_parts(request_headers: Mapping[str, str]) -> tuple[str, int, list[bytes]] | None:
    """Id, timestamp and the `v1` signatures of a request, or None when a header is
    missing or malformed. Header names are compared without regard to case."""
    lowered: dict[str, object] = {
        str(name).lower(): value for name, value in request_headers.items()
    }
    msg_id, stamp = lowered.get(ID_HEADER), lowered.get(TIMESTAMP_HEADER)
    signatures = lowered.get(SIGNATURE_HEADER)
    if not _valid_id(msg_id) or not isinstance(stamp, str) or not isinstance(signatures, str):
        return None
    if not _STAMP.fullmatch(stamp):
        return None
    given = [
        part[len(_VERSION) + 1 :].encode("utf-8")
        for part in signatures.split(" ")
        if part.startswith(f"{_VERSION},")
    ]
    return (str(msg_id), int(stamp), given) if given else None


def event_type(entry: str, name: str, version: int) -> str:
    """The CloudEvents ``type`` of an event: ``<entry-id>/<event-name>@<version>``,
    for example ``paperless.documents/document.added@1``."""
    if not _matches(_ENTRY, entry):
        raise ValueError("entry must be an exposes entry id")
    if not _matches(_NAME, name):
        raise ValueError("name must be dotted lower case, as in exposes[].events[]")
    if not _whole_seconds(version) or version < 1:
        raise ValueError("version must be a whole number of at least 1")
    return f"{entry}/{name}@{version}"


def cloud_event(
    entry: str,
    name: str,
    version: int,
    data: Mapping[str, Any],
    *,
    event_id: str | None = None,
    occurred: datetime | None = None,
) -> dict[str, Any]:
    """A CloudEvents 1.0 event in structured form: ``source`` is the providing
    entry, ``type`` from :func:`event_type`, ``id`` new unless given (a retry passes
    the first attempt's id), ``time`` in UTC. ``data`` must match the event's
    ``payload_schema`` and carry no content above its ``data_class_max``."""
    stamp = occurred if occurred is not None else datetime.now(UTC)
    if stamp.tzinfo is None:
        raise ValueError("occurred must carry a time zone")
    identifier = event_id if event_id is not None else str(uuid.uuid4())
    if not _valid_id(identifier):
        raise ValueError("event_id must be 1 to 255 printable ASCII characters")
    return {
        "specversion": SPEC_VERSION,
        "id": identifier,
        "source": entry,
        "type": event_type(entry, name, version),
        "time": stamp.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "datacontenttype": "application/json",
        "data": dict(data),
    }


def _matches(pattern: re.Pattern[str], value: object) -> bool:
    return isinstance(value, str) and pattern.fullmatch(value) is not None
