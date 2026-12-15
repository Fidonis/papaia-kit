"""``AuditWriter``: outbox in the caller's transaction, ordered delivery to ``papaia-audit``.

A source writes each event with :meth:`AuditWriter.write` inside the same
database transaction as the effect it records. A delivery loop
(:meth:`AuditWriter.run`) sends the outbox in ``source_seq`` order, at most
:data:`~papaia_kit.audit.outbox.MAX_BATCH` rows per call, and deletes a row only
after ``papaia-audit`` acknowledged it with its ``seq``. Failed calls are
retried with exponential backoff; repeated rows are dropped by ``papaia-audit``
through ``source_seq``. The source keeps working while ``papaia-audit`` is
unreachable; the outbox grows (:meth:`AuditWriter.status`).

A writer that knows its ``source`` name quarantines a row ``papaia-audit``
refuses for good (``422 audit.invalid_submission``): the row goes to the table
``audit_outbox_quarantine`` next to the outbox and a marker row takes its
``source_seq``, so the rows after it are delivered and the chain stays gapless.
The circuit breaker keeps its record in ``audit_outbox_breaker``. Every other
refusal holds the outbox as before.

:class:`AsyncAuditWriter` is the same for asyncio applications (for example
FastAPI) with an async database driver. The rules are in ``contract/audit.md``.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import random
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import (
    AbstractAsyncContextManager,
    AbstractContextManager,
    closing,
    contextmanager,
    suppress,
)
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from papaia_kit.audit.outbox import (
    MAX_BATCH,
    QUARANTINE_CODE,
    QUARANTINE_STATUS,
    AckError,
    Dialect,
    OutboxError,
    OutboxStatements,
    OutboxStatus,
    QuarantineEntry,
    check_row,
    delivery_writer,
    encode_batch,
    encode_row,
    event_time,
    outbox_ddl,
    parse_ack,
    prepare_row,
    quarantine_marker,
    refusal_action,
    resume_backed,
    resume_row,
)
from papaia_kit.audit.transport import AsyncIngestTransport, IngestError, IngestTransport
from papaia_kit.halt import DIR_VARIABLE, write_lock_active

__all__ = [
    "AsyncAuditWriter",
    "AsyncConnection",
    "AuditWriter",
    "Backoff",
    "Connection",
    "DeliveryResult",
    "FileAuditWriter",
    "QuarantinePolicy",
    "QuarantineStore",
]

_log = logging.getLogger(__name__)


# A DB-API 2.0 connection (PEP 249), for example of sqlite3 or psycopg: the
# writer calls conn.cursor() and conn.commit() and the PEP 249 methods
# execute, fetchone, fetchall and close on what conn.cursor() returns.
Connection = Any


# Receives the quarantine entries an archive run removes; it must have stored them
# durably when it returns, and raise if it could not (nothing is removed then).
QuarantineStore = Callable[[Sequence[QuarantineEntry]], None]

_WINDOW = timedelta(hours=1)
# An entry counts for the breaker only up to this far ahead of now (a clock set back, an
# entry made by hand), as in the core.
_SKEW = timedelta(minutes=5)
# select_marked: source_seq, body or marker, whether it is a marker.
_MARKER_COLUMN = 2
_QUARANTINE_TABLES = ("audit_outbox_quarantine", "audit_outbox_breaker")
_GRANTS = "SELECT, INSERT and DELETE"
# Logged once per writer when the quarantine cannot see a platform update.
_NO_UPDATE_SIGNAL = "no_update_signal"


class _UnacknowledgedError(Exception):
    """The answer acknowledged no row; ``reason`` is ``bad_ack`` or ``not_acknowledged``."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class AsyncConnection(Protocol):
    """The async connection of psycopg and aiosqlite: ``await conn.execute(...)``.

    ``async rollback()`` is optional (psycopg and aiosqlite have it). A
    connection without it delivers as before, but a writer with ``source``
    then quarantines nothing (``quarantine_unavailable``) and cannot reset the
    breaker, since a failed statement could not be undone.
    """

    async def execute(self, sql: str, params: Sequence[Any] = ..., /) -> Any: ...
    async def commit(self) -> Any: ...


@dataclass(frozen=True)
class DeliveryResult:
    """Outcome of one delivery call.

    ``error`` is ``None`` or one of ``unreachable``, ``tls``, ``rejected``,
    ``bad_response`` (transport), ``bad_ack``, ``not_acknowledged`` (response),
    ``corrupt_row`` and ``outbox_unavailable`` (outbox), ``marker_refused``,
    ``upgrade_underway``, ``quarantine_limit``, ``quarantine_full`` and
    ``quarantine_unavailable`` (quarantine: a table of it is missing or not
    granted; the row waits, the log names the table). ``quarantined`` counts
    the rows replaced by their marker in this call.
    """

    sent: int
    acknowledged: int
    error: str | None = None
    quarantined: int = 0

    @property
    def ok(self) -> bool:
        return self.error is None


class Backoff:
    """Exponential backoff with equal jitter: ``min(cap, base * 2**attempt)``, halved at random.

    Jitter spreads the retries of many sources after a restart of ``papaia-audit``.
    """

    def __init__(
        self, base: float = 1.0, cap: float = 60.0, rng: random.Random | None = None
    ) -> None:
        if not base > 0 or not cap >= base:
            raise ValueError("backoff needs 0 < base <= cap")
        self.base = base
        self.cap = cap
        self._rng = rng or random.Random()  # noqa: S311 - jitter, not a secret

    def delay(self, attempt: int) -> float:
        ceiling = min(self.cap, self.base * 2.0 ** min(attempt, 62))
        return ceiling / 2 + self._rng.random() * ceiling / 2


class _Core:
    """Options and the decisions shared by the sync and the async writer."""

    def __init__(
        self,
        dialect: Dialect,
        batch_size: int,
        backoff: Backoff | None,
        idle_interval: float,
        *,
        source: str | None,
        quarantine: QuarantinePolicy | None,
    ) -> None:
        if isinstance(batch_size, bool) or not 1 <= batch_size <= MAX_BATCH:
            raise ValueError(f"batch_size must be 1 to {MAX_BATCH}")
        if not idle_interval > 0:
            raise ValueError("idle_interval must be positive")
        self.dialect = dialect
        self.sql = OutboxStatements.for_dialect(dialect)
        self.batch_size = batch_size
        self.backoff = backoff or Backoff()
        self.idle_interval = idle_interval
        if source is not None:
            delivery_writer(source)  # refuses a name papaia-audit does not take
        self.source = source
        self.quarantine = quarantine or QuarantinePolicy()
        self._reported: set[str] = set()

    @property
    def select(self) -> str:
        return self.sql.select_marked if self.source else self.sql.select_batch

    def batch(self, rows: Sequence[Any]) -> tuple[list[int], bytes, bool]:
        """Source_seqs and body of a batch, and whether its first row is a marker."""
        seqs: list[int] = []
        bodies: list[str] = []
        for row in rows:
            source_seq, body = row[0], row[1]
            check_row(source_seq, body)
            seqs.append(source_seq)
            bodies.append(body)
        first_is_marker = len(rows[0]) > _MARKER_COLUMN and bool(rows[0][_MARKER_COLUMN])
        return seqs, encode_batch(bodies), first_is_marker

    @staticmethod
    def acknowledged(reply: bytes, sent: Sequence[int]) -> dict[int, int]:
        """The acknowledged rows; raises :class:`_UnacknowledgedError` for none."""
        try:
            acknowledged = parse_ack(reply, sent)
        except AckError:
            raise _UnacknowledgedError("bad_ack") from None
        if not acknowledged:
            raise _UnacknowledgedError("not_acknowledged")
        return acknowledged

    def refused(self, sent: int, error: IngestError, first_is_marker: bool) -> DeliveryResult:
        """The result of a refusal that quarantines nothing."""
        if self.on_refusal(error, first_is_marker) == "marker_refused":
            return self.failed(sent, "marker_refused", _held(error))
        return self.failed(sent, error.reason, _kept(error))

    def on_refusal(
        self, error: IngestError, first_is_marker: bool
    ) -> Literal["quarantine", "marker_refused", "hold"]:
        """The step after papaia-audit did not take the first row of the batch."""
        if not self.source or refusal_action(error.status, error.code) == "hold":
            return "hold"
        return "marker_refused" if first_is_marker else "quarantine"

    def gate(self, used: int, recent: int, entry: tuple[Any, ...]) -> str | None:
        """Why the refused row waits instead of being quarantined, or ``None``.

        ``used`` is the size of the quarantine in bytes, ``recent`` the entries of
        the last hour and ``entry`` the parameters of the new entry. In the core's
        order: an upgrade underway, the breaker, a full quarantine.
        """
        if self.quarantine.upgrade_is_underway():
            return "upgrade_underway"
        if not self.quarantine.sees_updates() and _NO_UPDATE_SIGNAL not in self._reported:
            self._reported.add(_NO_UPDATE_SIGNAL)
            _log.warning(
                "audit quarantine without an update signal (%s): neither state_dir nor %s is "
                "set, so a row refused during a platform update is quarantined, not held "
                "(contract/audit.md)",
                _NO_UPDATE_SIGNAL,
                DIR_VARIABLE,
            )
        if recent >= self.quarantine.max_per_hour:
            return "quarantine_limit"
        if used + _entry_bytes(entry) > self.quarantine.max_bytes:
            return "quarantine_full"
        return None

    def window(self, now: float) -> tuple[str, str, str]:
        """Parameters of the breaker's count: the hour's bounds, the skew ahead included,
        and the latest resume that counts (the same end)."""
        moment = datetime.fromtimestamp(now, UTC)
        until = event_time(moment + _SKEW)
        return event_time(moment - _WINDOW), until, until

    @staticmethod
    def stamp(now: float) -> str:
        return event_time(datetime.fromtimestamp(now, UTC))

    def prune_before(self) -> tuple[str]:
        """Breaker records made before this no longer count."""
        moment = datetime.fromtimestamp(self.quarantine.clock(), UTC)
        return (event_time(moment - _WINDOW),)

    def resume(self, sub: str, correlation_id: object) -> dict[str, Any]:
        """The audit row of a breaker reset by ``sub``."""
        if self.source is None:
            raise OutboxError("a breaker reset needs the writer's source name")
        stamp = self.stamp(self.quarantine.clock())
        return resume_row(self.source, sub=sub, correlation_id=correlation_id, time=stamp)

    def entry(self, source_seq: int, body: str, now: float) -> tuple[Any, ...]:
        """Parameters of ``quarantine_insert`` for the refused row."""
        source = self.source
        if source is None:
            raise OutboxError("quarantine without a source name")
        line = body.encode("utf-8")
        stamp = self.stamp(now)
        code = QUARANTINE_CODE  # the one refusal that quarantines (refusal_action)
        marker = quarantine_marker(
            source, delivery_writer(source), source_seq, line, code, time=stamp
        )
        digest = hashlib.sha256(line).hexdigest()
        return (source_seq, stamp, code, digest, body, encode_row(marker), source_seq, body)

    @staticmethod
    def marker_untaken(error: IngestError) -> bool:
        # As the core: only the refusal that quarantines takes the entry back; any other
        # failure keeps it, and its marker is sent again.
        return error.status == QUARANTINE_STATUS and error.code == QUARANTINE_CODE

    def next_wait(self, result: DeliveryResult, attempt: int) -> tuple[float, int]:
        """Seconds to wait before the next call, and the next attempt number."""
        if not result.ok:
            return self.backoff.delay(attempt), attempt + 1
        if result.sent == self.batch_size or result.quarantined:
            return 0.0, 0
        return self.idle_interval, 0

    def quarantine_problem(self, error: BaseException) -> str | None:
        """What a database error says about the quarantine's tables, or ``None``
        (always ``None`` for a writer without ``source``, which never quarantines)."""
        return self.table_problem(error) if self.source else None

    @staticmethod
    def table_problem(error: BaseException) -> str | None:
        """A missing table (sqlite, SQLSTATE 42P01) or privilege (SQLSTATE 42501) of the
        quarantine, or ``None``; it names the table from the fixed list, never the
        driver's text."""
        if not isinstance(error, Exception):
            return None
        if _is_missing_table(error):
            state = "is missing"
        elif _sqlstate(error) == "42501":
            state = f"is not granted ({_GRANTS} needed)"
        else:
            return None
        named = [table for table in _QUARANTINE_TABLES if table in str(error)]
        return f"{' or '.join(named or _QUARANTINE_TABLES)} {state}"

    def report(self, problem: str) -> None:
        """Log a quarantine that cannot be used, once per writer and problem."""
        if problem not in self._reported:
            self._reported.add(problem)
            _log.warning(
                "audit quarantine unavailable: %s; refused rows wait (contract/audit.md)",
                problem,
            )

    def not_reset(self, failure: BaseException) -> None:
        """Raise an :class:`OutboxError` naming the table for a reset that failed on it."""
        problem = self.quarantine_problem(failure)
        if problem is not None:
            raise OutboxError(f"the breaker reset was not recorded: {problem}") from None

    def unavailable(self, sent: int, problem: str) -> DeliveryResult:
        self.report(problem)
        return self.failed(sent, "quarantine_unavailable", "held")

    @staticmethod
    def failed(sent: int, error: str, note: str) -> DeliveryResult:
        # Reason codes and counts only: never an event, a response or a path.
        _log.warning("audit delivery failed: %s (%d rows, %s)", error, sent, note)
        return DeliveryResult(sent=sent, acknowledged=0, error=error)

    @staticmethod
    def quarantined(source_seq: int, error: IngestError) -> DeliveryResult:
        _log.warning("audit row quarantined: source_seq %d (%s)", source_seq, error.code)
        return DeliveryResult(sent=1, acknowledged=1, quarantined=1)


@dataclass(frozen=True)
class QuarantinePolicy:
    """Limits of the quarantine of a writer with a ``source`` (contract/audit.md).

    ``max_per_hour`` is the breaker: from that many entries made within the last
    hour and after the last breaker reset (:meth:`AuditWriter.resume_breaker`) a
    refused row holds the outbox with ``quarantine_limit``. The breaker counts
    its own records in ``audit_outbox_breaker``, so neither a restart nor an
    archive of the quarantine resets it. ``max_bytes`` is the cap: when
    the new entry (refused line and marker, UTF-8) would take the quarantine past
    it, the row holds with ``quarantine_full``. 0 turns quarantining off.

    While the platform is being updated a refused row holds with
    ``upgrade_underway`` (papaia-audit may be older or newer than the source
    for a while). By default the writer reads the core's write lock
    (:func:`~papaia_kit.halt.write_lock_active`) in ``state_dir``, or else in
    the mounted state folder that ``PAPAIA_HALT_DIR`` names; with neither there
    is no such hold. ``upgrade_underway`` replaces that check by a callable
    that returns true during an update; one that raises counts as true.
    ``clock`` gives the time in seconds since the epoch.
    """

    max_per_hour: int = 3
    max_bytes: int = 64 * 1024 * 1024
    upgrade_underway: Callable[[], bool] | None = None
    clock: Callable[[], float] = time.time
    state_dir: str | os.PathLike[str] | None = None

    def __post_init__(self) -> None:
        for name in ("max_per_hour", "max_bytes"):
            if not _count(getattr(self, name)):
                raise ValueError(f"{name} must be an integer of at least 0")

    def upgrade_is_underway(self) -> bool:
        if self.upgrade_underway is not None:
            try:
                return bool(self.upgrade_underway())
            except Exception:  # an unreadable update state counts as an update
                return True
        folder = self._state_folder()
        return write_lock_active(Path(folder)) if folder else False

    def sees_updates(self) -> bool:
        """Whether an update can be seen at all: a callable, ``state_dir`` or the
        folder ``PAPAIA_HALT_DIR`` names. Without one a row refused during an
        update is quarantined instead of held."""
        return self.upgrade_underway is not None or bool(self._state_folder())

    def _state_folder(self) -> str | os.PathLike[str] | None:
        # One reading for the hold and for the warning: an empty folder is none.
        return self.state_dir if self.state_dir is not None else os.environ.get(DIR_VARIABLE)


def _count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _entry_bytes(entry: Sequence[Any]) -> int:
    """UTF-8 bytes of the line and the marker of ``quarantine_insert`` parameters."""
    return len(str(entry[4]).encode("utf-8")) + len(str(entry[5]).encode("utf-8"))


def _entry(row: Sequence[Any]) -> QuarantineEntry:
    seq, at, reason, digest, line, marker, delivered = row
    return QuarantineEntry(int(seq), at, reason, digest, line, marker, bool(delivered))


def _unbacked(rows: Sequence[Any]) -> list[str]:
    return [
        str(made_at)
        for seq, made_at, correlation, body, last, first in rows
        if not resume_backed(int(seq), correlation, body, int(last or 0), first)
    ]


def _held(error: IngestError) -> str:
    return f"held, {error.detail}" if error.detail else "held"


def _next_seq(row: Any) -> int:
    if row is None:
        raise OutboxError("audit outbox is not set up; run ensure_schema() or outbox_ddl()")
    return int(row[0])


class AuditWriter:
    """Blocking writer for DB-API connections.

    ``connect`` returns a context manager yielding a connection to the source's
    database; the writer uses it for its own delivery transactions, never for
    the caller's. ``transport`` is usually an
    :class:`~papaia_kit.audit.transport.HttpsIngestTransport`.

    ``source`` is the source name ``papaia-audit`` knows this writer by (the
    name in its client certificate). With it, a row ``papaia-audit`` refuses
    for good is quarantined and replaced by its marker (``contract/audit.md``),
    within the limits of ``quarantine`` (:class:`QuarantinePolicy`); without
    it, such a row holds the outbox.

    Run exactly one delivery loop per source. A second loop would only resend
    rows (``papaia-audit`` drops the repeats), never reorder them.
    """

    def __init__(
        self,
        connect: Callable[[], AbstractContextManager[Any]],
        transport: IngestTransport,
        *,
        dialect: Dialect = "sqlite",
        batch_size: int = MAX_BATCH,
        backoff: Backoff | None = None,
        idle_interval: float = 1.0,
        source: str | None = None,
        quarantine: QuarantinePolicy | None = None,
    ) -> None:
        self._core = _Core(
            dialect, batch_size, backoff, idle_interval, source=source, quarantine=quarantine
        )
        self._connect = connect
        self._transport = transport

    def ensure_schema(self) -> None:
        """Create the outbox tables if missing (or run :func:`outbox_ddl` in a migration)."""
        with self._connect() as conn:
            cur = conn.cursor()
            try:
                for statement in outbox_ddl(self._core.dialect):
                    cur.execute(statement)
            finally:
                cur.close()
            conn.commit()

    def write(self, conn: Connection, event: Mapping[str, Any]) -> int:
        """Add ``event`` to the outbox in the caller's open transaction; return its ``source_seq``.

        The caller commits or rolls back. The event must not carry
        ``source_seq``, ``source``, ``seq``, ``prev_hash`` or ``hash``; an
        invalid event raises :class:`~papaia_kit.audit.AuditEventError` before
        anything is written.
        """
        sql = self._core.sql
        cur = conn.cursor()
        try:
            prepare_row(event, 1)  # reject before the counter row is locked
            cur.execute(sql.next_seq)
            source_seq = _next_seq(cur.fetchone())
            created_at, body = prepare_row(event, source_seq)
            cur.execute(sql.insert, (source_seq, created_at, body))
        except Exception as error:
            if _is_missing_table(error):
                raise OutboxError("audit outbox is not set up; run ensure_schema()") from None
            raise
        finally:
            cur.close()
        return source_seq

    def deliver_once(self) -> DeliveryResult:
        """Send the oldest batch and delete the acknowledged rows.

        A row refused for good is quarantined and its marker sent in its place
        (with ``source`` only); the call then reports one row sent.
        """
        core = self._core
        with self._connect() as conn:
            rows, problem = self._select(conn)
            conn.commit()
            if not rows:
                return DeliveryResult(sent=0, acknowledged=0)
            try:
                seqs, body, first_is_marker = core.batch(rows)
            except OutboxError:
                return core.failed(len(rows), "corrupt_row", "held")
            try:
                acknowledged = core.acknowledged(self._transport.send(body), seqs)
            except IngestError as error:
                if core.on_refusal(error, first_is_marker) != "quarantine":
                    return core.refused(len(seqs), error, first_is_marker)
                return self._replace(conn, seqs, rows[0][1], error, problem)
            except _UnacknowledgedError as problem:
                return core.failed(len(seqs), problem.reason, "kept")
            _execute_each(conn, core.sql.delete, [(seq,) for seq in sorted(acknowledged)])
            conn.commit()
        return DeliveryResult(sent=len(seqs), acknowledged=len(acknowledged))

    def _replace(
        self,
        conn: Connection,
        seqs: Sequence[int],
        body: str,
        error: IngestError,
        problem: str | None,
    ) -> DeliveryResult:
        """Quarantine the refused first row, or hold when the quarantine cannot be used."""
        core = self._core
        if problem is not None:
            return core.unavailable(len(seqs), problem)
        try:
            return self._quarantine(conn, seqs[0], body, error)
        except Exception as failure:
            problem = core.quarantine_problem(failure)
            if problem is None:
                raise
            conn.rollback()
            return core.unavailable(1, problem)

    def _select(self, conn: Connection) -> tuple[list[Any], str | None]:
        """The oldest rows; without the quarantine's table the plain rows and why."""
        core = self._core
        try:
            return _fetchall(conn, core.select, (core.batch_size,)), None
        except Exception as failure:
            problem = core.quarantine_problem(failure)
            if problem is None:
                raise
            conn.rollback()
            core.report(problem)
            return _fetchall(conn, core.sql.select_batch, (core.batch_size,)), problem

    def _quarantine(
        self, conn: Connection, source_seq: int, body: str, error: IngestError
    ) -> DeliveryResult:
        """Replace the refused first row by its marker (contract/audit.md).

        The entry is committed before the marker is sent, so a crash at any
        point leaves either no entry (the row is refused and quarantined again)
        or an entry whose marker is sent in place of the row from then on.
        """
        core = self._core
        now = core.quarantine.clock()
        used, recent = _fetchall(conn, core.sql.quarantine_counts, core.window(now))[0]
        entry = core.entry(source_seq, body, now)
        held = core.gate(int(used), int(recent), entry)
        if held is not None:
            conn.commit()
            return core.failed(1, held, _held(error))
        _execute_each(conn, core.sql.quarantine_insert, [entry])
        _execute_each(conn, core.sql.breaker_insert, [(entry[0], entry[1], entry[3])])
        found = _fetchall(conn, core.sql.quarantine_entry, (source_seq,))
        conn.commit()
        if not found:
            # The row left the outbox or changed meanwhile: nothing to replace.
            return DeliveryResult(sent=0, acknowledged=0)
        digest, marker = found[0]
        try:
            core.acknowledged(self._transport.send(encode_batch([marker])), [source_seq])
        except IngestError as again:
            if core.marker_untaken(again):
                _execute_each(conn, core.sql.quarantine_take_back, [(source_seq, digest, marker)])
                _execute_each(conn, core.sql.breaker_take_back, [(source_seq, source_seq)])
                conn.commit()
                return core.failed(1, error.reason, _held(error))
            return core.failed(1, again.reason, _kept(again))
        except _UnacknowledgedError as problem:
            return core.failed(1, problem.reason, "kept")
        _execute_each(conn, core.sql.delete, [(source_seq,)])
        conn.commit()
        return core.quarantined(source_seq, error)

    def status(self) -> OutboxStatus:
        """Depth, oldest source time and quarantine (``papaia_audit_outbox_depth``)."""
        sql = self._core.sql
        with self._connect() as conn:
            depth, oldest = _fetchall(conn, sql.status)[0]
            counts = self._read_quarantine(conn, sql.quarantine_status, 0)
            conn.commit()
        quarantined, waiting = counts[0] if counts else (0, 0)
        return OutboxStatus(int(depth), oldest, int(quarantined), int(waiting))

    def _read_quarantine(self, conn: Connection, statement: str, table: int) -> list[Any]:
        """Rows of a read of the quarantine's ``table`` (0 entries, 1 breaker); none
        while it is missing or not granted, which is logged once (as the delivery)."""
        core = self._core
        if not _fetchall(conn, core.sql.quarantine_tables)[0][table]:
            return []
        try:
            return _fetchall(conn, statement)
        except Exception as failure:
            problem = core.table_problem(failure)
            if problem is None:
                raise
            conn.rollback()
            core.report(problem)
            return []

    def quarantine_entries(self) -> list[QuarantineEntry]:
        """The quarantine, in ``source_seq`` order; none in an outbox without its table."""
        sql = self._core.sql
        with self._connect() as conn:
            rows = self._read_quarantine(conn, sql.quarantine_list, 0)
            conn.commit()
        return [_entry(row) for row in rows]

    def resume_breaker(self, sub: str, *, correlation_id: object = None) -> int:
        """Reset the circuit breaker (``papaia-kit audit quarantine --resume``).

        Writes the audit row of the reset (:func:`resume_row`, by ``sub``) to the
        outbox and, in the same transaction, the resume record that names it:
        the entries before it no longer count, so the next refused rows are
        quarantined at once instead of after the hour. Without the row there is
        no reset. Needs ``source``. Returns the row's ``source_seq``.
        """
        row = self._core.resume(sub, correlation_id)
        with self._connect() as conn:
            try:
                source_seq = self.write(conn, row)
                params = (source_seq, row["time"], row["correlation_id"])
                _execute_each(conn, self._core.sql.breaker_resume, [params])
                conn.commit()
            except BaseException as failure:
                conn.rollback()
                self._core.not_reset(failure)
                raise
        return source_seq

    def unbacked_resumes(self) -> list[str]:
        """Times of the resume records that no resume row backs (:func:`resume_backed`)."""
        sql = self._core.sql
        with self._connect() as conn:
            rows = self._read_quarantine(conn, sql.breaker_resumes, 1)
            conn.commit()
        return _unbacked(rows)

    def archive_quarantine(self, store: QuarantineStore) -> int:
        """Hand the entries whose marker was acknowledged to ``store``, then remove them.

        ``store`` must keep them durably before it returns (for example as a
        file next to the audit exports); when it raises, nothing is removed.
        Each entry is removed by its exact content, so an entry that changed
        meanwhile stays. Entries whose row still waits in the outbox stay: the
        delivery sends their marker from there. The breaker's records stay until
        they are older than its hour, so an archive (for example by cron) does
        not reset it. Returns the number removed.
        """
        entries = [entry for entry in self.quarantine_entries() if entry.delivered]
        if not entries:
            return 0
        store(entries)
        removed = 0
        sql = self._core.sql
        with self._connect() as conn:
            for entry in entries:
                seq = entry.source_seq
                params = (seq, entry.sha256, entry.marker, seq)
                removed += len(_fetchall(conn, sql.quarantine_archive, params))
            if _fetchall(conn, sql.quarantine_tables)[0][1]:
                _execute_each(conn, sql.breaker_prune, [self._core.prune_before()])
            conn.commit()
        return removed

    def run(self, stop: threading.Event) -> None:
        """Deliver until ``stop`` is set; meant for a dedicated thread."""
        attempt = 0
        while not stop.is_set():
            try:
                result = self.deliver_once()
            except Exception as error:  # the loop must survive a database outage
                result = self._core.failed(0, "outbox_unavailable", type(error).__name__)
            wait, attempt = self._core.next_wait(result, attempt)
            if wait:
                stop.wait(wait)


def _fetchall(conn: Connection, sql: str, params: Sequence[Any] | None = None) -> list[Any]:
    cur = conn.cursor()
    try:
        if params is None:
            cur.execute(sql)  # no parameter parsing: the statement has no placeholder
        else:
            cur.execute(sql, params)
        return list(cur.fetchall())
    finally:
        cur.close()


def _execute_each(conn: Connection, sql: str, params: Sequence[Sequence[Any]]) -> None:
    cur = conn.cursor()
    try:
        for values in params:
            cur.execute(sql, values)
    finally:
        cur.close()


class AsyncAuditWriter:
    """:class:`AuditWriter` for asyncio applications with an async database driver.

    ``connect`` returns an async context manager yielding an
    :class:`AsyncConnection`; ``transport`` is usually a
    :class:`~papaia_kit.audit.transport.ThreadedIngestTransport` around an
    :class:`~papaia_kit.audit.transport.HttpsIngestTransport`. In FastAPI,
    start :meth:`run` as a task in the lifespan handler and set the event on
    shutdown. ``source`` and the quarantine options as for :class:`AuditWriter`.
    """

    def __init__(
        self,
        connect: Callable[[], AbstractAsyncContextManager[Any]],
        transport: AsyncIngestTransport,
        *,
        dialect: Dialect = "sqlite",
        batch_size: int = MAX_BATCH,
        backoff: Backoff | None = None,
        idle_interval: float = 1.0,
        source: str | None = None,
        quarantine: QuarantinePolicy | None = None,
    ) -> None:
        self._core = _Core(
            dialect, batch_size, backoff, idle_interval, source=source, quarantine=quarantine
        )
        self._connect = connect
        self._transport = transport

    async def ensure_schema(self) -> None:
        async with self._connect() as conn:
            for statement in outbox_ddl(self._core.dialect):
                await conn.execute(statement)
            await conn.commit()

    async def write(self, conn: AsyncConnection, event: Mapping[str, Any]) -> int:
        """See :meth:`AuditWriter.write`."""
        sql = self._core.sql
        try:
            prepare_row(event, 1)
            cur = await conn.execute(sql.next_seq)
            source_seq = _next_seq(await cur.fetchone())
            created_at, body = prepare_row(event, source_seq)
            await conn.execute(sql.insert, (source_seq, created_at, body))
        except Exception as error:
            if _is_missing_table(error):
                raise OutboxError("audit outbox is not set up; run ensure_schema()") from None
            raise
        return source_seq

    async def deliver_once(self) -> DeliveryResult:
        """See :meth:`AuditWriter.deliver_once`."""
        core = self._core
        async with self._connect() as conn:
            rows, problem = await self._select(conn)
            await conn.commit()
            if not rows:
                return DeliveryResult(sent=0, acknowledged=0)
            try:
                seqs, body, first_is_marker = core.batch(rows)
            except OutboxError:
                return core.failed(len(rows), "corrupt_row", "held")
            try:
                acknowledged = core.acknowledged(await self._transport.send(body), seqs)
            except IngestError as error:
                if core.on_refusal(error, first_is_marker) != "quarantine":
                    return core.refused(len(seqs), error, first_is_marker)
                return await self._replace(conn, seqs, rows[0][1], error, problem)
            except _UnacknowledgedError as problem:
                return core.failed(len(seqs), problem.reason, "kept")
            for source_seq in sorted(acknowledged):
                await conn.execute(core.sql.delete, (source_seq,))
            await conn.commit()
        return DeliveryResult(sent=len(seqs), acknowledged=len(acknowledged))

    async def _replace(
        self,
        conn: AsyncConnection,
        seqs: Sequence[int],
        body: str,
        error: IngestError,
        problem: str | None,
    ) -> DeliveryResult:
        """See :meth:`AuditWriter._replace`."""
        core = self._core
        if problem is not None:
            return core.unavailable(len(seqs), problem)
        try:
            return await self._quarantine(conn, seqs[0], body, error)
        except Exception as failure:
            problem = core.quarantine_problem(failure)
            if problem is None:
                raise
            await _rollback(conn)
            return core.unavailable(1, problem)

    async def _select(self, conn: AsyncConnection) -> tuple[list[Any], str | None]:
        """See :meth:`AuditWriter._select`; without ``rollback()`` the plain rows."""
        core = self._core
        if core.source and not _can_roll_back(conn):
            core.report(_NO_ROLLBACK)
            return await _afetchall(conn, core.sql.select_batch, (core.batch_size,)), _NO_ROLLBACK
        try:
            return await _afetchall(conn, core.select, (core.batch_size,)), None
        except Exception as failure:
            problem = core.quarantine_problem(failure)
            if problem is None:
                raise
            await _rollback(conn)
            core.report(problem)
            return await _afetchall(conn, core.sql.select_batch, (core.batch_size,)), problem

    async def _quarantine(
        self, conn: AsyncConnection, source_seq: int, body: str, error: IngestError
    ) -> DeliveryResult:
        """See :meth:`AuditWriter._quarantine`."""
        core = self._core
        now = core.quarantine.clock()
        counts = await _afetchall(conn, core.sql.quarantine_counts, core.window(now))
        entry = core.entry(source_seq, body, now)
        held = core.gate(int(counts[0][0]), int(counts[0][1]), entry)
        if held is not None:
            await conn.commit()
            return core.failed(1, held, _held(error))
        await conn.execute(core.sql.quarantine_insert, entry)
        await conn.execute(core.sql.breaker_insert, (entry[0], entry[1], entry[3]))
        found = await _afetchall(conn, core.sql.quarantine_entry, (source_seq,))
        await conn.commit()
        if not found:
            return DeliveryResult(sent=0, acknowledged=0)
        digest, marker = found[0]
        try:
            core.acknowledged(await self._transport.send(encode_batch([marker])), [source_seq])
        except IngestError as again:
            if core.marker_untaken(again):
                await conn.execute(core.sql.quarantine_take_back, (source_seq, digest, marker))
                await conn.execute(core.sql.breaker_take_back, (source_seq, source_seq))
                await conn.commit()
                return core.failed(1, error.reason, _held(error))
            return core.failed(1, again.reason, _kept(again))
        except _UnacknowledgedError as problem:
            return core.failed(1, problem.reason, "kept")
        await conn.execute(core.sql.delete, (source_seq,))
        await conn.commit()
        return core.quarantined(source_seq, error)

    async def status(self) -> OutboxStatus:
        """See :meth:`AuditWriter.status`."""
        sql = self._core.sql
        async with self._connect() as conn:
            depth, oldest = (await _afetchall(conn, sql.status))[0]
            counts = await self._read_quarantine(conn, sql.quarantine_status, 0)
            await conn.commit()
        quarantined, waiting = counts[0] if counts else (0, 0)
        return OutboxStatus(int(depth), oldest, int(quarantined), int(waiting))

    async def _read_quarantine(
        self, conn: AsyncConnection, statement: str, table: int
    ) -> list[Any]:
        """See :meth:`AuditWriter._read_quarantine`."""
        core = self._core
        if not (await _afetchall(conn, core.sql.quarantine_tables))[0][table]:
            return []
        try:
            return await _afetchall(conn, statement)
        except Exception as failure:
            problem = core.table_problem(failure)
            if problem is None:
                raise
            await _rollback(conn)
            core.report(problem)
            return []

    async def quarantine_entries(self) -> list[QuarantineEntry]:
        """See :meth:`AuditWriter.quarantine_entries`."""
        sql = self._core.sql
        async with self._connect() as conn:
            rows = await self._read_quarantine(conn, sql.quarantine_list, 0)
            await conn.commit()
        return [_entry(row) for row in rows]

    async def resume_breaker(self, sub: str, *, correlation_id: object = None) -> int:
        """See :meth:`AuditWriter.resume_breaker`."""
        row = self._core.resume(sub, correlation_id)
        async with self._connect() as conn:
            if not _can_roll_back(conn):
                raise OutboxError(f"the breaker reset was not recorded: {_NO_ROLLBACK}")
            try:
                source_seq = await self.write(conn, row)
                params = (source_seq, row["time"], row["correlation_id"])
                await conn.execute(self._core.sql.breaker_resume, params)
                await conn.commit()
            except BaseException as failure:
                await _rollback(conn)
                self._core.not_reset(failure)
                raise
        return source_seq

    async def unbacked_resumes(self) -> list[str]:
        """See :meth:`AuditWriter.unbacked_resumes`."""
        sql = self._core.sql
        async with self._connect() as conn:
            rows = await self._read_quarantine(conn, sql.breaker_resumes, 1)
            await conn.commit()
        return _unbacked(rows)

    async def archive_quarantine(self, store: QuarantineStore) -> int:
        """See :meth:`AuditWriter.archive_quarantine`; ``store`` runs in a worker thread."""
        entries = [entry for entry in await self.quarantine_entries() if entry.delivered]
        if not entries:
            return 0
        # store() writes a file or calls a service: off the event loop.
        await asyncio.to_thread(store, entries)
        removed = 0
        sql = self._core.sql
        async with self._connect() as conn:
            for entry in entries:
                seq = entry.source_seq
                params = (seq, entry.sha256, entry.marker, seq)
                removed += len(await _afetchall(conn, sql.quarantine_archive, params))
            if (await _afetchall(conn, sql.quarantine_tables))[0][1]:
                await conn.execute(sql.breaker_prune, self._core.prune_before())
            await conn.commit()
        return removed

    async def run(self, stop: asyncio.Event) -> None:
        """Deliver until ``stop`` is set."""
        attempt = 0
        while not stop.is_set():
            try:
                result = await self.deliver_once()
            except Exception as error:  # the loop must survive a database outage
                result = self._core.failed(0, "outbox_unavailable", type(error).__name__)
            wait, attempt = self._core.next_wait(result, attempt)
            if wait:
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=wait)


_NO_ROLLBACK = "the database connection has no rollback()"


def _can_roll_back(conn: object) -> bool:
    return callable(getattr(conn, "rollback", None))


async def _rollback(conn: object) -> None:
    """Roll back when the connection can (see :class:`AsyncConnection`)."""
    rollback = getattr(conn, "rollback", None)
    if callable(rollback):
        await rollback()


async def _afetchall(
    conn: AsyncConnection, sql: str, params: Sequence[Any] | None = None
) -> list[Any]:
    cur = await (conn.execute(sql) if params is None else conn.execute(sql, params))
    return list(await cur.fetchall())


class FileAuditWriter(AuditWriter):
    """:class:`AuditWriter` with an outbox in a SQLite file of its own (governance GV-01, E-52).

    For a source without a database of its own, such as an MCP server whose
    effect happens in a remote service: the outbox cannot share a transaction
    with the effect, so :meth:`record` writes each event in a transaction of
    its own. Call it right after the remote call returns (``allowed`` or
    ``error``) and before answering. A crash between the remote call and
    :meth:`record` loses that one row; this is the named residual risk of E-52.

    ``path`` is an absolute file path on a persistent volume, so the outbox
    survives a restart. The directory is created with mode 0700 if missing and
    tightened to 0700 if it belongs to this user; the file is created with
    mode 0600. A symbolic link at either place, a directory or file of another
    user, or a path that is not a regular file is refused with
    :class:`~papaia_kit.audit.outbox.OutboxError`. The outbox tables are
    created on construction. The database runs in WAL mode with
    ``synchronous=FULL``, so a committed row survives a power loss.

    An asyncio server calls :meth:`record` through ``asyncio.to_thread``.
    Run one delivery loop (:meth:`AuditWriter.run`) per file, in a thread.
    ``source`` and the quarantine options as for :class:`AuditWriter`; the
    quarantine is a table of the same file.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        transport: IngestTransport,
        *,
        batch_size: int = MAX_BATCH,
        backoff: Backoff | None = None,
        idle_interval: float = 1.0,
        busy_timeout: float = 5.0,
        source: str | None = None,
        quarantine: QuarantinePolicy | None = None,
    ) -> None:
        file = Path(path)
        if not str(path) or not file.is_absolute():
            raise ValueError("the audit outbox needs an absolute file path")
        if not busy_timeout > 0:
            raise ValueError("busy_timeout must be positive")
        self.path = file
        self._busy_timeout = busy_timeout
        _private_directory(file.parent)
        _private_file(file)
        super().__init__(
            self._open,
            transport,
            dialect="sqlite",
            batch_size=batch_size,
            backoff=backoff,
            idle_interval=idle_interval,
            source=source,
            quarantine=quarantine,
        )
        with self._open() as conn:
            # Persistent per database file; readers do not block the writer.
            conn.execute("PRAGMA journal_mode=WAL")
        self.ensure_schema()

    @contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=self._busy_timeout)) as conn:
            conn.execute("PRAGMA synchronous=FULL")
            yield conn

    def record(self, event: Mapping[str, Any]) -> int:
        """Write ``event`` to the outbox in a transaction of its own; return its ``source_seq``.

        The row is committed when this returns. An invalid event raises
        :class:`~papaia_kit.audit.AuditEventError` and stores nothing.
        """
        with self._open() as conn:
            try:
                source_seq = self.write(conn, event)
                conn.commit()
            except BaseException:
                conn.rollback()
                raise
        return source_seq


def _private_directory(directory: Path) -> None:
    """The outbox directory: created 0700, or an existing own directory tightened to 0700."""
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        pass
    except OSError as error:
        raise OutboxError(f"audit outbox directory cannot be created ({error.strerror})") from None
    info = directory.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise OutboxError("audit outbox directory must be a directory, not a link")
    if info.st_uid != os.geteuid():
        raise OutboxError("audit outbox directory must belong to the user of the source")
    if stat.S_IMODE(info.st_mode) != _DIRECTORY_MODE:
        directory.chmod(_DIRECTORY_MODE)


def _private_file(file: Path) -> None:
    """The outbox file: created 0600 without following a link, or an own regular file."""
    try:
        descriptor = os.open(
            file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, _FILE_MODE
        )
    except FileExistsError:
        pass
    except OSError as error:
        raise OutboxError(f"audit outbox file cannot be created ({error.strerror})") from None
    else:
        os.close(descriptor)
    info = file.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise OutboxError("audit outbox must be a regular file, not a link")
    if info.st_uid != os.geteuid():
        raise OutboxError("audit outbox file must belong to the user of the source")
    if stat.S_IMODE(info.st_mode) & 0o077:
        file.chmod(_FILE_MODE)


_DIRECTORY_MODE = 0o700
_FILE_MODE = 0o600


def _kept(error: IngestError) -> str:
    return f"kept, {error.detail}" if error.detail else "kept"


def _sqlstate(error: Exception) -> object:
    """SQLSTATE of a psycopg 3 (``sqlstate``) or psycopg2 (``pgcode``) error."""
    return getattr(error, "sqlstate", None) or getattr(error, "pgcode", None)


def _is_missing_table(error: Exception) -> bool:
    """True for "no such table" (sqlite) and "undefined table" (PostgreSQL, SQLSTATE 42P01).

    psycopg 3 carries the SQLSTATE as ``sqlstate``, psycopg2 as ``pgcode``.
    """
    if "42P01" in (getattr(error, "sqlstate", None), getattr(error, "pgcode", None)):
        return True
    return type(error).__name__ == "OperationalError" and "no such table" in str(error)
