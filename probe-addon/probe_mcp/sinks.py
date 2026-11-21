"""Where the probe delivers: audit rows (papaia-audit or a test file) and its event.

The event goes to the event input named in the settings, signed after the
Standard Webhooks scheme (https://www.standardwebhooks.com/): headers
``webhook-id``, ``webhook-timestamp`` and ``webhook-signature``
(``v1,<base64 HMAC-SHA256 over id.timestamp.body>``) with the shared secret
``whsec_<base64>`` read from a file.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import logging
import os
import stat
import threading
import time
import urllib.request
from pathlib import Path

from papaia_kit.audit.transport import HttpsIngestTransport, IngestTransport
from papaia_kit.audit.writer import Backoff
from probe_mcp.config import Settings
from probe_mcp.store import Store

_log = logging.getLogger("probe_mcp")
SECRET_PREFIX = "whsec_"  # noqa: S105 - the scheme prefix, not a secret
MAX_SECRET_BYTES = 1024
EVENT_TIMEOUT = 5.0


class JsonLinesTransport:
    """Audit sink of a test stack: appends each submission as one JSON line to a file.

    The server suite of the kit reads this file. It acknowledges every row it
    wrote, so the outbox behaves as with papaia-audit.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._seq = 0
        self._lock = threading.Lock()

    def send(self, body: bytes) -> bytes:
        lines = [line for line in body.decode("utf-8").splitlines() if line]
        acknowledged = []
        with self._lock:
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o640)
            with os.fdopen(fd, "a", encoding="utf-8") as handle:
                for line in lines:
                    handle.write(line + "\n")
                    self._seq += 1
                    source_seq = json.loads(line)["source_seq"]
                    acknowledged.append({"source_seq": source_seq, "seq": self._seq})
        return json.dumps({"acknowledged": acknowledged}).encode("utf-8")


def audit_transport(settings: Settings) -> IngestTransport:
    if settings.audit_file is not None:
        return JsonLinesTransport(settings.audit_file)
    return HttpsIngestTransport(
        cert_file=settings.audit_cert, key_file=settings.audit_key, ca_file=settings.audit_ca
    )


def read_secret(path: Path) -> bytes:
    """The key of a ``whsec_`` secret; refuses links and files others can read."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & stat.S_IRWXO:
            raise ValueError("the event secret must be a regular file not readable by others")
        raw = handle.read(MAX_SECRET_BYTES + 1).decode("ascii", errors="strict").strip()
    if len(raw) > MAX_SECRET_BYTES or not raw.startswith(SECRET_PREFIX):
        raise ValueError("the event secret must have the form whsec_<base64>")
    key = base64.b64decode(raw.removeprefix(SECRET_PREFIX), validate=True)
    if len(key) < 24:  # noqa: PLR2004 - Standard Webhooks: 24 to 64 bytes
        raise ValueError("the event secret is too short")
    return key


def signature(key: bytes, webhook_id: str, timestamp: int, body: str) -> str:
    signed = f"{webhook_id}.{timestamp}.{body}".encode()
    digest = hmac.new(key, signed, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode("ascii")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


class EventSender:
    """Delivers the event outbox in order; a row is dropped only after a 2xx answer."""

    def __init__(self, store: Store, url: str, key: bytes) -> None:
        self._store = store
        self._url = url
        self._key = key
        self._backoff = Backoff(base=1.0, cap=60.0)
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def deliver_once(self) -> bool:
        """Send the oldest event; True when one was delivered."""
        with self._store.transaction() as tx:
            row = tx.next_event()
        if row is None:
            return False
        event_id, webhook_id, body = row
        # The time of this attempt: the receiver refuses timestamps older than 300 s.
        timestamp = int(time.time())
        request = urllib.request.Request(  # noqa: S310 - URL checked in Settings
            self._url,
            data=body.encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "webhook-id": webhook_id,
                "webhook-timestamp": str(timestamp),
                "webhook-signature": signature(self._key, webhook_id, timestamp, body),
            },
        )
        try:
            with self._opener.open(request, timeout=EVENT_TIMEOUT) as response:
                status = response.status
        except (OSError, http.client.HTTPException) as error:
            _log.warning("event delivery failed: %s", type(error).__name__)
            return False
        if not 200 <= status < 300:  # noqa: PLR2004
            _log.warning("event delivery refused: status %s", status)
            return False
        with self._store.transaction() as tx:
            tx.drop_event(event_id)
        return True

    def run(self, stop: threading.Event) -> None:
        attempt = 0
        while not stop.is_set():
            try:
                delivered = self.deliver_once()
            except Exception as error:  # the loop must survive a database outage
                _log.warning("event outbox unavailable: %s", type(error).__name__)
                delivered = False
            if delivered:
                attempt = 0
                continue
            with self._store.transaction() as tx:
                pending = tx.next_event() is not None
            stop.wait(self._backoff.delay(attempt) if pending else 0.5)
            attempt = attempt + 1 if pending else 0
