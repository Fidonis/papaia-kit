"""``papaia-kit audit status|quarantine OUTBOX``: the state of a SQLite audit outbox.

For the outbox file of :class:`~papaia_kit.audit.writer.FileAuditWriter` (and
any other SQLite outbox), so that ``doctor`` checks and the operator's alerting
can read it without the source running:

- ``status`` prints the rows waiting, the age of the oldest and the quarantine;
  exit 1 when the oldest row waited longer than ``--warn-minutes`` or the
  quarantine holds an entry, so a stuck source is reported.
- ``quarantine`` lists the quarantined rows (``source_seq``, reason, SHA-256,
  time; never the row). With ``--archive DIR`` it moves the entries whose
  marker ``papaia-audit`` acknowledged into a new file in ``DIR`` (mode 0600),
  then removes them from the outbox file.

Exit 0 fine, 1 warning, 2 file missing, unreadable or not an outbox.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import stat
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import AbstractContextManager, closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from papaia_kit.audit.outbox import OutboxStatus, QuarantineEntry
from papaia_kit.audit.transport import IngestError
from papaia_kit.audit.writer import AuditWriter

__all__ = ["QUARANTINE_FORMAT", "add_parser", "archive_line", "run"]

EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2
# contract/audit.md: doctor warns from an oldest row older than 15 minutes.
WARN_MINUTES = 15
# One archived entry per line, as the core files its quarantine entries.
QUARANTINE_FORMAT = "papaia.audit-quarantine/1"


def add_parser(groups: Any) -> None:
    """Arguments of ``audit``; ``groups`` is the top-level subparsers action."""
    audit = groups.add_parser("audit", help="audit outbox of a source (SQLite file)")
    sub = audit.add_subparsers(dest="command", required=True)
    status = sub.add_parser("status", help="rows waiting, age of the oldest, quarantine")
    status.add_argument("outbox", type=Path, help="SQLite file of the audit outbox")
    status.add_argument(
        "--warn-minutes",
        type=_minutes,
        default=WARN_MINUTES,
        help=f"warn when the oldest row waited longer (default {WARN_MINUTES})",
    )
    status.add_argument("--json", action="store_true", help="print the status as JSON")
    quarantine = sub.add_parser("quarantine", help="rows papaia-audit refused, by source_seq")
    quarantine.add_argument("outbox", type=Path, help="SQLite file of the audit outbox")
    quarantine.add_argument(
        "--archive",
        type=Path,
        metavar="DIR",
        help="move the entries whose marker was acknowledged into a new file in DIR",
    )


def run(args: argparse.Namespace) -> int:
    path: Path = args.outbox
    try:
        _regular_file(path)
        if args.command == "status":
            return _status(_writer(path, writable=False), args.warn_minutes, as_json=args.json)
        if args.archive is None:
            return _listing(_writer(path, writable=False).quarantine_entries())
        return _archive(_writer(path, writable=True), args.archive)
    except sqlite3.Error as exc:
        print(f"error: {path}: not a readable audit outbox ({type(exc).__name__})", file=sys.stderr)
    except OSError as exc:
        print(f"error: {exc.strerror or type(exc).__name__}: {exc.filename}", file=sys.stderr)
    except ValueError:
        print(f"error: {path}: a quarantine entry is damaged; nothing removed", file=sys.stderr)
    return EXIT_USAGE


def archive_line(entry: QuarantineEntry) -> str:
    """One archived entry: the refused line, its SHA-256 and its marker, as JSON."""
    record = {
        "format": QUARANTINE_FORMAT,
        "time": entry.quarantined_at,
        "source_seq": entry.source_seq,
        "reason": entry.reason,
        "sha256": entry.sha256,
        "line": entry.line,
        "marker": json.loads(entry.marker),
    }
    return json.dumps(record, sort_keys=True, ensure_ascii=False)


def _minutes(text: str) -> int:
    if not text.isdigit() or int(text) < 1:
        raise argparse.ArgumentTypeError("a whole number of minutes, at least 1")
    return int(text)


def _regular_file(path: Path) -> None:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError(0, "not a file", str(path))


class _NoIngest:
    """These commands read and tidy the outbox; they never deliver."""

    def send(self, body: bytes) -> bytes:
        raise IngestError("unreachable", "no transport")


def _writer(path: Path, *, writable: bool) -> AuditWriter:
    # mode=ro / mode=rw never create a missing file.
    uri = path.resolve().as_uri() + ("?mode=rw" if writable else "?mode=ro")

    @contextmanager
    def connect() -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(uri, uri=True, timeout=5.0)) as conn:
            yield conn

    opener: Callable[[], AbstractContextManager[Any]] = connect
    return AuditWriter(opener, _NoIngest())


def _status(writer: AuditWriter, warn_minutes: int, *, as_json: bool) -> int:
    status = writer.status()
    age = status.age_seconds(datetime.now(UTC))
    warnings = _warnings(status, age, warn_minutes)
    if as_json:
        print(
            json.dumps(
                {
                    "depth": status.depth,
                    "oldest_time": status.oldest_time,
                    "age_seconds": age,
                    "quarantined": status.quarantined,
                    "quarantine_waiting": status.quarantine_waiting,
                },
                sort_keys=True,
            )
        )
    else:
        oldest = f", the oldest for {age} s" if age is not None else ""
        print(
            f"audit outbox: {status.depth} rows waiting{oldest}; "
            f"{status.quarantined} in quarantine ({status.quarantine_waiting} waiting)"
        )
    for warning in warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return EXIT_FAIL if warnings else EXIT_OK


def _warnings(status: OutboxStatus, age: int | None, warn_minutes: int) -> list[str]:
    warnings = []
    if status.depth and age is not None and age > warn_minutes * 60:
        warnings.append(
            f"the oldest of {status.depth} rows waited {age // 60} minutes for papaia-audit"
        )
    if status.quarantined:
        warnings.append(
            f"{status.quarantined} rows papaia-audit refused are in quarantine; "
            "see 'papaia-kit audit quarantine'"
        )
    return warnings


def _listing(entries: Sequence[QuarantineEntry]) -> int:
    for entry in entries:
        state = "delivered" if entry.delivered else "waiting"
        print(
            f"source_seq {entry.source_seq}  {entry.reason}  sha256:{entry.sha256}  "
            f"{entry.quarantined_at}  marker {state}"
        )
    print(f"quarantine: {len(entries)} entries")
    return EXIT_OK


def _archive(writer: AuditWriter, directory: Path) -> int:
    written: list[Path] = []

    def store(entries: Sequence[QuarantineEntry]) -> None:
        written.append(_write_archive(directory, entries))

    removed = writer.archive_quarantine(store)
    if not written:
        print("quarantine: no entry whose marker was acknowledged")
        return EXIT_OK
    print(f"quarantine: {removed} entries archived in {written[0]}")
    return EXIT_OK


def _write_archive(directory: Path, entries: Sequence[QuarantineEntry]) -> Path:
    """A new file of ``entries`` in ``directory`` (0700), mode 0600, synced."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = directory.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise OSError(0, "not a directory", str(directory))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    data = "".join(archive_line(entry) + "\n" for entry in entries).encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    number = 1
    while True:
        target = directory / (
            f"quarantine-{stamp}.jsonl" if number == 1 else f"quarantine-{stamp}-{number}.jsonl"
        )
        try:
            descriptor = os.open(target, flags, 0o600)
        except FileExistsError:
            number += 1
            continue
        break
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    folder = os.open(directory, os.O_RDONLY | os.O_CLOEXEC)
    try:
        os.fsync(folder)  # the new name survives a crash before the entries are removed
    finally:
        os.close(folder)
    return target
