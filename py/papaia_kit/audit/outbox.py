"""The source's audit outbox: tables, statements and the ingest wire format.

Everything here is free of I/O so that the sync and the async writer share one
implementation of the rules in ``contract/audit.md`` ("Writer and ingest").
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Literal

from papaia_kit.audit import AuditEventError, validate_event
from papaia_kit.correlation import accept_correlation_id

Dialect = Literal["sqlite", "postgres"]

# Rows per ingest call (governance GV-01).
MAX_BATCH = 500
# An acknowledgement of 500 rows is about 20 KiB; anything far larger is not one.
MAX_ACK_BYTES = 256 * 1024

# The refusal of papaia-audit that quarantines the first row of a batch: the row
# itself can never be stored. Every other answer holds the outbox (RefusalAction).
QUARANTINE_STATUS = 422
QUARANTINE_CODE = "audit.invalid_submission"
# Refusal codes of papaia-audit are "audit." plus a short name; anything else in
# a refusal body is ignored, so a log line never carries a response.
_INGEST_CODE = re.compile(r"audit\.[a-z_]{1,40}")
_MAX_REFUSAL_BYTES = 64 * 1024

# The marker row that takes the source_seq of a quarantined row (contract/audit.md,
# "A row that is never accepted"). The same row as the core's deliveries send.
MARKER_OPERATION = "audit_outbox.quarantine"
MARKER_CATALOG = "audit_outbox"  # catalog_id is "<source>.audit_outbox"
MARKER_OBJECT_TYPE = "audit_row"
DELIVERY_COMPONENT = "audit-delivery"  # writer is "<source>/audit-delivery"
# The audit row of a breaker reset (`papaia-kit audit quarantine --resume`), as the
# core's `papaia-ctl audit quarantine --resume` writes it.
RESUME_OPERATION = "audit_quarantine.resume"
RESUME_OBJECT_TYPE = "audit_quarantine"
RESUME_COMPONENT = "audit-quarantine"  # writer is "<source>/audit-quarantine"
_SOURCE_NAME = re.compile(r"[a-z][a-z0-9-]{0,62}")
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%S.%fZ"

# Fields the writer (source_seq) or papaia-audit (source, seq, prev_hash, hash)
# assign. validate_event rejects the latter for a submission; source_seq is
# refused here so that a caller cannot pick its own counter value.
_ASSIGNED = ("source_seq",)

__all__ = [
    "DELIVERY_COMPONENT",
    "MARKER_CATALOG",
    "MARKER_OBJECT_TYPE",
    "MARKER_OPERATION",
    "MAX_ACK_BYTES",
    "MAX_BATCH",
    "QUARANTINE_CODE",
    "QUARANTINE_STATUS",
    "RESUME_COMPONENT",
    "RESUME_OBJECT_TYPE",
    "RESUME_OPERATION",
    "AckError",
    "Dialect",
    "OutboxError",
    "OutboxStatements",
    "OutboxStatus",
    "QuarantineEntry",
    "RefusalAction",
    "check_row",
    "delivery_writer",
    "encode_batch",
    "encode_row",
    "event_time",
    "ingest_error_code",
    "outbox_ddl",
    "parse_ack",
    "prepare_row",
    "quarantine_marker",
    "refusal_action",
    "resume_backed",
    "resume_row",
]

RefusalAction = Literal["quarantine", "hold"]


class OutboxError(RuntimeError):
    """The outbox is missing or holds a row that cannot be delivered."""


class AckError(ValueError):
    """The ingest response is not a valid acknowledgement of the batch."""


@dataclass(frozen=True)
class OutboxStatus:
    """Rows waiting for delivery, the source time of the oldest one, and the quarantine.

    ``quarantined`` counts the entries in ``audit_outbox_quarantine``: rows
    papaia-audit refused, each replaced by its marker. ``quarantine_waiting`` is
    the part of them whose marker is not acknowledged yet (the row is still in
    the outbox). Both stay 0 for a writer without ``source``.
    """

    depth: int
    oldest_time: str | None
    quarantined: int = 0
    quarantine_waiting: int = 0

    def age_seconds(self, now: datetime | None = None) -> int | None:
        """Whole seconds the oldest waiting row has waited, from its source ``time``.

        ``None`` for an empty outbox or a time that is not the event format; 0
        for a row whose time lies ahead of ``now`` (clock skew).
        """
        if self.oldest_time is None:
            return None
        try:
            oldest = datetime.strptime(self.oldest_time, _TIME_FORMAT).replace(tzinfo=UTC)
        except ValueError:
            return None
        moment = now or datetime.now(UTC)
        return max(0, int((moment - oldest).total_seconds()))


@dataclass(frozen=True)
class QuarantineEntry:
    """A row papaia-audit refused, as kept next to the outbox.

    ``line`` is the refused row exactly as it was sent; ``marker`` the row that
    took its ``source_seq``; ``sha256`` the hex digest of ``line``, which the
    marker names as ``detail.statement_hash``. ``delivered`` is true once
    papaia-audit acknowledged the marker.
    """

    source_seq: int
    quarantined_at: str
    reason: str
    sha256: str
    line: str
    marker: str
    delivered: bool


_DDL: dict[str, tuple[str, ...]] = {
    "sqlite": (
        "CREATE TABLE IF NOT EXISTS audit_outbox_state ("
        " id INTEGER PRIMARY KEY CHECK (id = 1),"
        " last_source_seq INTEGER NOT NULL CHECK (last_source_seq >= 0))",
        "INSERT INTO audit_outbox_state (id, last_source_seq) VALUES (1, 0)"
        " ON CONFLICT (id) DO NOTHING",
        "CREATE TABLE IF NOT EXISTS audit_outbox ("
        " source_seq INTEGER PRIMARY KEY CHECK (source_seq >= 1),"
        " created_at TEXT NOT NULL,"
        " body TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS audit_outbox_quarantine ("
        " source_seq INTEGER PRIMARY KEY CHECK (source_seq >= 1),"
        " quarantined_at TEXT NOT NULL,"
        " reason TEXT NOT NULL,"
        " sha256 TEXT NOT NULL,"
        " line TEXT NOT NULL,"
        " marker TEXT NOT NULL)",
        "CREATE TABLE IF NOT EXISTS audit_outbox_breaker ("
        " kind TEXT NOT NULL CHECK (kind IN ('quarantine', 'resume')),"
        " source_seq INTEGER NOT NULL CHECK (source_seq >= 1),"
        " made_at TEXT NOT NULL,"
        " correlation_id TEXT,"
        " PRIMARY KEY (kind, source_seq))",
    ),
    "postgres": (
        "CREATE TABLE IF NOT EXISTS audit_outbox_state ("
        " id smallint PRIMARY KEY CHECK (id = 1),"
        " last_source_seq bigint NOT NULL CHECK (last_source_seq >= 0))",
        "INSERT INTO audit_outbox_state (id, last_source_seq) VALUES (1, 0)"
        " ON CONFLICT (id) DO NOTHING",
        "CREATE TABLE IF NOT EXISTS audit_outbox ("
        " source_seq bigint PRIMARY KEY CHECK (source_seq >= 1),"
        " created_at text NOT NULL,"
        " body text NOT NULL)",
        "CREATE TABLE IF NOT EXISTS audit_outbox_quarantine ("
        " source_seq bigint PRIMARY KEY CHECK (source_seq >= 1),"
        " quarantined_at text NOT NULL,"
        " reason text NOT NULL,"
        " sha256 text NOT NULL,"
        " line text NOT NULL,"
        " marker text NOT NULL)",
        "CREATE TABLE IF NOT EXISTS audit_outbox_breaker ("
        " kind text NOT NULL CHECK (kind IN ('quarantine', 'resume')),"
        " source_seq bigint NOT NULL CHECK (source_seq >= 1),"
        " made_at text NOT NULL,"
        " correlation_id text,"
        " PRIMARY KEY (kind, source_seq))",
    ),
}


def outbox_ddl(dialect: Dialect) -> tuple[str, ...]:
    """Statements that create the outbox tables; safe to run on every start."""
    if dialect not in _DDL:
        raise ValueError(f"unknown dialect {dialect!r}; expected 'sqlite' or 'postgres'")
    return _DDL[dialect]


# The bytes of all quarantine entries (line and marker, UTF-8), and the breaker's
# count: the quarantines in audit_outbox_breaker made within its hour and after the
# last resume. One dated more than the skew ahead of now does not count, nor does a
# resume dated that far ahead. Parameters: the hour's start, its end (now plus the
# skew) and that end again.
_QUARANTINE_COUNTS: dict[str, str] = {
    "sqlite": "SELECT (SELECT COALESCE(SUM(length(CAST(line AS BLOB))"
    " + length(CAST(marker AS BLOB))), 0) FROM audit_outbox_quarantine),"
    " (SELECT COUNT(*) FROM audit_outbox_breaker b"
    " WHERE b.kind = 'quarantine' AND b.made_at BETWEEN ? AND ?"
    " AND b.made_at > COALESCE((SELECT MAX(r.made_at) FROM audit_outbox_breaker r"
    " WHERE r.kind = 'resume' AND r.made_at <= ?), ''))",
    "postgres": "SELECT (SELECT COALESCE(SUM(octet_length(line) + octet_length(marker)), 0)"
    " FROM audit_outbox_quarantine),"
    " (SELECT COUNT(*) FROM audit_outbox_breaker b"
    " WHERE b.kind = 'quarantine' AND b.made_at BETWEEN ? AND ?"
    " AND b.made_at > COALESCE((SELECT MAX(r.made_at) FROM audit_outbox_breaker r"
    " WHERE r.kind = 'resume' AND r.made_at <= ?), ''))",
}

# Whether the quarantine's two tables exist, as two counts (0 or 1).
_QUARANTINE_TABLES: dict[str, str] = {
    "sqlite": "SELECT COUNT(CASE WHEN name = 'audit_outbox_quarantine' THEN 1 END),"
    " COUNT(CASE WHEN name = 'audit_outbox_breaker' THEN 1 END)"
    " FROM sqlite_master WHERE type = 'table'",
    "postgres": "SELECT CASE WHEN to_regclass('audit_outbox_quarantine') IS NULL THEN 0 ELSE 1"
    " END, CASE WHEN to_regclass('audit_outbox_breaker') IS NULL THEN 0 ELSE 1 END",
}


def _quarantine_statements(dialect: Dialect) -> dict[str, str]:
    """The quarantine's statements, with ``?`` placeholders."""
    return {
        # A quarantined row is sent as its marker, under the same source_seq; the
        # third column says which rows are markers.
        "select_marked": "SELECT o.source_seq, COALESCE(q.marker, o.body), q.marker IS NOT NULL"
        " FROM audit_outbox o"
        " LEFT JOIN audit_outbox_quarantine q ON q.source_seq = o.source_seq"
        " ORDER BY o.source_seq LIMIT ?",
        "quarantine_counts": _QUARANTINE_COUNTS[dialect],
        # Only while the outbox row still holds exactly the refused line; a second
        # delivery that got there first keeps its entry (DO NOTHING).
        "quarantine_insert": "INSERT INTO audit_outbox_quarantine"
        " (source_seq, quarantined_at, reason, sha256, line, marker)"
        " SELECT ?, ?, ?, ?, ?, ?"
        " WHERE EXISTS (SELECT 1 FROM audit_outbox WHERE source_seq = ? AND body = ?)"
        " ON CONFLICT (source_seq) DO NOTHING",
        "quarantine_entry": "SELECT sha256, marker FROM audit_outbox_quarantine"
        " WHERE source_seq = ?",
        # The breaker's record of an entry made now (source_seq, quarantined_at,
        # sha256): archiving the entry leaves it, so the breaker still counts it.
        "breaker_insert": "INSERT INTO audit_outbox_breaker (kind, source_seq, made_at)"
        " SELECT 'quarantine', source_seq, quarantined_at FROM audit_outbox_quarantine"
        " WHERE source_seq = ? AND quarantined_at = ? AND sha256 = ?"
        " ON CONFLICT (kind, source_seq) DO UPDATE SET made_at = excluded.made_at",
        # Entries leave by their exact content, never by position.
        "quarantine_take_back": "DELETE FROM audit_outbox_quarantine"
        " WHERE source_seq = ? AND sha256 = ? AND marker = ?",
        # A taken-back entry does not count: its record goes once the entry is gone.
        "breaker_take_back": "DELETE FROM audit_outbox_breaker"
        " WHERE kind = 'quarantine' AND source_seq = ?"
        " AND NOT EXISTS (SELECT 1 FROM audit_outbox_quarantine WHERE source_seq = ?)",
        # A resume names the audit row that records it (source_seq, correlation id).
        "breaker_resume": "INSERT INTO audit_outbox_breaker"
        " (kind, source_seq, made_at, correlation_id) VALUES ('resume', ?, ?, ?)",
        # Records from before the breaker's hour no longer count.
        "breaker_prune": "DELETE FROM audit_outbox_breaker WHERE made_at < ?",
        "breaker_resumes": "SELECT b.source_seq, b.made_at, b.correlation_id, o.body,"
        " (SELECT last_source_seq FROM audit_outbox_state WHERE id = 1),"
        " (SELECT MIN(source_seq) FROM audit_outbox)"
        " FROM audit_outbox_breaker b"
        " LEFT JOIN audit_outbox o ON o.source_seq = b.source_seq"
        " WHERE b.kind = 'resume' ORDER BY b.made_at, b.source_seq",
        "quarantine_tables": _QUARANTINE_TABLES[dialect],
        "quarantine_status": "SELECT COUNT(*), COUNT(o.source_seq) FROM audit_outbox_quarantine q"
        " LEFT JOIN audit_outbox o ON o.source_seq = q.source_seq",
        "quarantine_list": "SELECT q.source_seq, q.quarantined_at, q.reason, q.sha256, q.line,"
        " q.marker, o.source_seq IS NULL"
        " FROM audit_outbox_quarantine q"
        " LEFT JOIN audit_outbox o ON o.source_seq = q.source_seq"
        " ORDER BY q.source_seq",
        # Only an entry whose marker papaia-audit acknowledged (its row has left the
        # outbox) and only with the content that was archived; RETURNING counts what
        # left also with a driver that reports no rowcount.
        "quarantine_archive": "DELETE FROM audit_outbox_quarantine"
        " WHERE source_seq = ? AND sha256 = ? AND marker = ?"
        " AND NOT EXISTS (SELECT 1 FROM audit_outbox WHERE source_seq = ?)"
        " RETURNING source_seq",
    }


_SQLITE_QUARANTINE: Final = _quarantine_statements("sqlite")


@dataclass(frozen=True)
class OutboxStatements:
    """The writer's statements in the parameter style of one dialect.

    The quarantine's statements default to the SQLite text, so a caller that
    builds this from the first five statements keeps working; the writer
    always takes :meth:`for_dialect`.
    """

    next_seq: str
    insert: str
    select_batch: str
    delete: str
    status: str
    # The quarantine (only used by a writer with a source name).
    select_marked: str = _SQLITE_QUARANTINE["select_marked"]
    quarantine_counts: str = _SQLITE_QUARANTINE["quarantine_counts"]
    quarantine_insert: str = _SQLITE_QUARANTINE["quarantine_insert"]
    quarantine_entry: str = _SQLITE_QUARANTINE["quarantine_entry"]
    breaker_insert: str = _SQLITE_QUARANTINE["breaker_insert"]
    quarantine_take_back: str = _SQLITE_QUARANTINE["quarantine_take_back"]
    breaker_take_back: str = _SQLITE_QUARANTINE["breaker_take_back"]
    breaker_resume: str = _SQLITE_QUARANTINE["breaker_resume"]
    breaker_prune: str = _SQLITE_QUARANTINE["breaker_prune"]
    breaker_resumes: str = _SQLITE_QUARANTINE["breaker_resumes"]
    quarantine_tables: str = _SQLITE_QUARANTINE["quarantine_tables"]
    quarantine_status: str = _SQLITE_QUARANTINE["quarantine_status"]
    quarantine_list: str = _SQLITE_QUARANTINE["quarantine_list"]
    quarantine_archive: str = _SQLITE_QUARANTINE["quarantine_archive"]

    @classmethod
    def for_dialect(cls, dialect: Dialect) -> OutboxStatements:
        outbox_ddl(dialect)
        # Statements are fixed text; only the placeholder differs (qmark for
        # sqlite3, format for psycopg). Values always travel as parameters.
        mark = "?" if dialect == "sqlite" else "%s"

        def bind(sql: str) -> str:
            return sql.replace("?", mark)

        return cls(
            # One row holds the counter. Updating it locks the row until the
            # caller's transaction ends, so numbers are gapless (a rollback
            # returns its number) and commit in counter order: delivery never
            # sees a later row before an earlier one.
            next_seq="UPDATE audit_outbox_state SET last_source_seq = last_source_seq + 1"
            " WHERE id = 1 RETURNING last_source_seq",
            insert=bind("INSERT INTO audit_outbox (source_seq, created_at, body) VALUES (?, ?, ?)"),
            select_batch=bind(
                "SELECT source_seq, body FROM audit_outbox ORDER BY source_seq LIMIT ?"
            ),
            delete=bind("DELETE FROM audit_outbox WHERE source_seq = ?"),
            status="SELECT COUNT(*), MIN(created_at) FROM audit_outbox",
            **{name: bind(sql) for name, sql in _quarantine_statements(dialect).items()},
        )


def prepare_row(event: Mapping[str, Any], source_seq: int) -> tuple[str, str]:
    """Validate ``event`` with its ``source_seq``; return ``(time, body)`` for the outbox.

    Raises :class:`AuditEventError` naming fields, never values.
    """
    if not isinstance(event, Mapping):
        raise AuditEventError(["$: not a JSON object"])
    for field in _ASSIGNED:
        if field in event:
            raise AuditEventError([f"$.{field}: assigned by the writer"])
    row = {**event, "source_seq": source_seq}
    validate_event(row, stage="submission")
    return str(row["time"]), encode_row(row)


def encode_row(row: Mapping[str, Any]) -> str:
    """The compact JSON of one row, as the outbox keeps it and the batch carries it."""
    return json.dumps(row, allow_nan=False, ensure_ascii=False, separators=(",", ":"))


def check_row(source_seq: object, body: object) -> None:
    """Refuse an outbox row whose body does not belong to its key."""
    if not isinstance(source_seq, int) or isinstance(source_seq, bool) or source_seq < 1:
        raise OutboxError("outbox row with an invalid source_seq")
    if not isinstance(body, str):
        raise OutboxError(f"outbox row {source_seq}: body is not text")
    try:
        row = json.loads(body)
    except ValueError:
        raise OutboxError(f"outbox row {source_seq}: body is not JSON") from None
    if not isinstance(row, dict) or row.get("source_seq") != source_seq:
        raise OutboxError(f"outbox row {source_seq}: body does not match its source_seq")


def encode_batch(bodies: Sequence[str]) -> bytes:
    """JSON lines, one compact event per line, in the order given."""
    if not 1 <= len(bodies) <= MAX_BATCH:
        raise ValueError(f"a batch holds 1 to {MAX_BATCH} rows")
    return "".join(body + "\n" for body in bodies).encode("utf-8")


def _reject_constant(name: str) -> object:
    raise ValueError(f"non-standard JSON constant {name}")


def parse_ack(raw: bytes, sent: Sequence[int]) -> dict[int, int]:
    """Map ``source_seq`` to the ``seq`` papaia-audit assigned, for rows of this batch.

    The response is ``{"acknowledged": [{"source_seq": n, "seq": m}, ...]}``.
    papaia-audit stores a batch in order and stops at the first row it does not
    store, so the entries must be the leading rows of ``sent``, in that order,
    with strictly rising ``seq``. Anything else raises :class:`AckError`, and
    the writer deletes nothing: deleting a later row while an earlier one stays
    would let the later row overtake it in the store. Messages never repeat the
    response.
    """
    if len(raw) > MAX_ACK_BYTES:
        raise AckError("acknowledgement too large")
    try:
        data = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError):
        raise AckError("acknowledgement is not JSON") from None
    if not isinstance(data, dict) or set(data) != {"acknowledged"}:
        raise AckError("acknowledgement must be an object with only 'acknowledged'")
    entries = data["acknowledged"]
    if not isinstance(entries, list) or len(entries) > len(sent):
        raise AckError("'acknowledged' must be a list no longer than the batch")
    acknowledged: dict[int, int] = {}
    last_seq = 0
    for expected, entry in zip(sent, entries, strict=False):
        if not isinstance(entry, dict) or set(entry) != {"source_seq", "seq"}:
            raise AckError("acknowledgement entry must hold exactly source_seq and seq")
        source_seq, seq = entry["source_seq"], entry["seq"]
        if not (_positive_int(source_seq) and _positive_int(seq)):
            raise AckError("acknowledgement entry with a non-positive or non-integer value")
        if source_seq != expected:
            raise AckError("acknowledgement is not the leading rows of the batch in order")
        if seq <= last_seq:
            raise AckError("acknowledgement seq does not rise with source_seq")
        acknowledged[source_seq] = seq
        last_seq = seq
    return acknowledged


def _positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


# --- refused rows: the decision and the marker ---------------------------------


def ingest_error_code(payload: bytes) -> str | None:
    """The reason code of a refusal body of papaia-audit (``{"error_code": "audit.…"}``).

    ``None`` for anything else: a body that is too large, not JSON, not an
    object, or whose ``error_code`` is not ``audit.`` plus a short name. The
    code is the only part of a refusal that may reach a log line.
    """
    if len(payload) > _MAX_REFUSAL_BYTES:
        return None
    try:
        data = json.loads(payload.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    code = data.get("error_code") if isinstance(data, dict) else None
    return code if isinstance(code, str) and _INGEST_CODE.fullmatch(code) else None


def refusal_action(status: int | None, code: str | None) -> RefusalAction:
    """What a delivery does when papaia-audit did not take the first row of a batch.

    ``status`` and ``code`` are the HTTP status and the reason code of the
    answer, ``None`` when there was none (timeout, TLS, connection). Only
    ``422`` with ``audit.invalid_submission`` says that this one row can never
    be stored: ``"quarantine"``. Everything else is ``"hold"``: the row stays
    first in the outbox and is sent again. That includes ``422
    audit.unsupported_format`` (the service is older than the row; updating it
    lets the row through), ``audit.source_seq_gap``, ``401``, ``403``, any
    ``5xx``, an unknown or missing code and every transport failure.
    """
    if status == QUARANTINE_STATUS and code == QUARANTINE_CODE:
        return "quarantine"
    return "hold"


def event_time(moment: datetime | None = None) -> str:
    """``time`` of a row: UTC with milliseconds (``2026-11-20T09:14:03.120Z``)."""
    moment = (moment or datetime.now(UTC)).astimezone(UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def delivery_writer(source: str) -> str:
    """``writer`` of the marker rows of ``source``: ``<source>/audit-delivery``."""
    _check_source(source)
    return f"{source}/{DELIVERY_COMPONENT}"


def quarantine_marker(
    source: str,
    writer: str,
    source_seq: int,
    line: bytes,
    code: str,
    *,
    time: str | None = None,
) -> dict[str, Any]:
    """The row sent in place of the refused outbox line ``line`` under its ``source_seq``.

    An ``operation`` row of the source itself (``sub``, ``azp`` and
    ``service_account`` are ``source``) on the catalog entry
    ``<source>.audit_outbox``, operation ``audit_outbox.quarantine``, effect
    ``write``, object ``audit_row``/``<source_seq>``, result ``error`` with the
    refusal ``code``. ``detail`` names the SHA-256 (``statement_hash``) and the
    length in bytes (``bytes``) of ``line``, never its content. The correlation
    id of the refused row is kept when it is a valid one; otherwise the marker
    gets a new one. ``time`` defaults to now.

    The arguments are those of the core's deliveries, and the row has the same
    fields in the same order, so a source and the core write the same marker.
    Raises :class:`ValueError` for a source name, ``source_seq`` or ``code``
    the row cannot carry; the returned row always passes
    :func:`~papaia_kit.audit.validate_event` as a submission.
    """
    _check_source(source)
    if not _positive_int(source_seq):
        raise ValueError("source_seq must be a positive integer")
    if not _is_ingest_code(code):
        raise ValueError("code must be a reason code of papaia-audit (audit.<name>)")
    if not isinstance(line, bytes):
        raise ValueError("line must be bytes")
    marker: dict[str, Any] = {
        "format": "papaia.audit/1",
        "time": time if time is not None else event_time(),
        "source_seq": source_seq,
        "correlation_id": accept_correlation_id(_correlation_of(line)),
        "writer": writer,
        "role": "server",
        "sub": source,
        "identity_kind": "service",
        "service_account": source,
        "azp": source,
        "aud": None,
        "catalog_id": f"{source}.{MARKER_CATALOG}",
        "operation": MARKER_OPERATION,
        "effect": "write",
        "object_ref": {"type": MARKER_OBJECT_TYPE, "id": str(source_seq)},
        "data_class": None,
        "result": "error",
        "error_code": code,
        "detail": {
            "statement_hash": "sha256:" + hashlib.sha256(line).hexdigest(),
            "bytes": len(line),
        },
        "event": "operation",
    }
    try:
        validate_event(marker, stage="submission")
    except AuditEventError as error:
        # Only the writer or the time can fail here; the problems name fields only.
        raise ValueError(f"marker rejected: {'; '.join(error.problems)}") from None
    return marker


def resume_row(
    source: str,
    *,
    sub: str,
    correlation_id: object = None,
    time: str | None = None,
) -> dict[str, Any]:
    """The audit row of a breaker reset of ``source``'s quarantine, without ``source_seq``.

    The fields of the core's ``papaia-ctl audit quarantine --resume`` row: the
    account that ran the command (``sub``, for example ``host:<login>``) acting
    as ``caller`` without an identity of the realm, writer
    ``<source>/audit-quarantine``, operation ``audit_quarantine.resume`` on the
    object ``audit_quarantine``/``<source>``, result ``allowed``, event
    ``config_changed``. An invalid ``correlation_id`` is replaced by a new one;
    ``time`` defaults to now. Raises :class:`ValueError` for a source name or a
    ``sub`` the row cannot carry.
    """
    _check_source(source)
    row: dict[str, Any] = {
        "format": "papaia.audit/1",
        "time": time if time is not None else event_time(),
        "correlation_id": accept_correlation_id(correlation_id),
        "writer": f"{source}/{RESUME_COMPONENT}",
        "role": "caller",
        "sub": sub,
        "identity_kind": None,
        "service_account": None,
        "azp": None,
        "aud": None,
        "origin_azp": None,
        "origin_source": None,
        "origin_asserted_by": None,
        "context": None,
        "catalog_id": None,
        "operation": RESUME_OPERATION,
        "effect": "write",
        "object_ref": {"type": RESUME_OBJECT_TYPE, "id": source},
        "data_class": None,
        "result": "allowed",
        "error_code": None,
        "client_ip": None,
        "detail": None,
        "event": "config_changed",
    }
    try:
        validate_event({**row, "source_seq": 1}, stage="submission")
    except AuditEventError as error:
        raise ValueError(f"resume row rejected: {'; '.join(error.problems)}") from None
    return row


def resume_backed(
    source_seq: int,
    correlation_id: object,
    body: str | None,
    last_source_seq: int,
    first_waiting: int | None,
) -> bool:
    """Whether the audit row a resume record names backs it (``breaker_resumes``).

    While the row waits in the outbox (``body``) it must be a resume row with
    the record's correlation id whose writer names the source it resumed; once
    delivered, its ``source_seq`` must lie within the counter
    (``last_source_seq``) and below the first row still waiting. A record that
    names no such row was not written by a resume (as ``doctor audit_outbox``
    of the core).
    """
    if body is None:
        return 0 < source_seq <= last_source_seq and (
            first_waiting is None or source_seq < first_waiting
        )
    try:
        row = json.loads(body)
    except ValueError:
        return False
    if not isinstance(row, dict):
        return False
    target = row.get("object_ref")
    name = target.get("id") if isinstance(target, dict) else None
    return (
        row.get("operation") == RESUME_OPERATION
        and row.get("correlation_id") == correlation_id
        and isinstance(name, str)
        and row.get("writer") == f"{name}/{RESUME_COMPONENT}"
    )


def _is_ingest_code(value: object) -> bool:
    return isinstance(value, str) and _INGEST_CODE.fullmatch(value) is not None


def _check_source(source: object) -> None:
    if not isinstance(source, str) or not _SOURCE_NAME.fullmatch(source):
        raise ValueError("source must be a source name of papaia-audit ([a-z][a-z0-9-]*)")


def _correlation_of(line: bytes) -> object:
    """The correlation id of the refused row, if it is a JSON object that has one."""
    try:
        row = json.loads(line.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    return row.get("correlation_id") if isinstance(row, dict) else None
