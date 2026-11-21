"""The probe's state: one SQLite file on the volume ``probe-data``.

Notes, the personal setting, the event outbox and the kit audit outbox live in
the same database, so every effect and its ``papaia.audit/1`` row commit in one
transaction. Notes are kept per person: a person only ever reaches the notes
filed under the ``sub`` of the verified token, so another person's note cannot
be named, found or told apart from a missing one.
"""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from papaia_kit.audit.transport import IngestTransport
from papaia_kit.audit.writer import FileAuditWriter

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS notes ("
    " owner TEXT NOT NULL, note_id TEXT NOT NULL, text TEXT NOT NULL,"
    " PRIMARY KEY (owner, note_id))",
    "CREATE TABLE IF NOT EXISTS settings ("
    " owner TEXT PRIMARY KEY, announce INTEGER NOT NULL, version INTEGER NOT NULL)",
    "CREATE TABLE IF NOT EXISTS event_outbox ("
    " id INTEGER PRIMARY KEY AUTOINCREMENT, webhook_id TEXT NOT NULL,"
    " created_at INTEGER NOT NULL, body TEXT NOT NULL)",
)


class Store:
    """Effects and their audit rows in one transaction (``with store.transaction() as tx``)."""

    def __init__(self, path: Path, transport: IngestTransport, *, idle_interval: float = 0.5):
        # FileAuditWriter creates the directory 0700 and the file 0600 and refuses links.
        self.writer = FileAuditWriter(path, transport, idle_interval=idle_interval)
        self.path = path
        with self.transaction() as tx:
            for statement in _SCHEMA:
                tx.conn.execute(statement)

    @contextmanager
    def transaction(self) -> Iterator[Transaction]:
        with closing(sqlite3.connect(self.path, timeout=5.0, isolation_level=None)) as conn:
            conn.execute("PRAGMA synchronous=FULL")
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield Transaction(conn, self.writer)
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")


class Transaction:
    def __init__(self, conn: sqlite3.Connection, writer: FileAuditWriter) -> None:
        self.conn = conn
        self._writer = writer

    def audit(self, event: Mapping[str, Any]) -> None:
        self._writer.write(self.conn, event)

    # -- notes -------------------------------------------------------------

    def note(self, owner: str, note_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT text FROM notes WHERE owner = ? AND note_id = ?", (owner, note_id)
        ).fetchone()
        return None if row is None else str(row[0])

    def note_ids(self, owner: str) -> list[str]:
        rows = self.conn.execute(
            "SELECT note_id FROM notes WHERE owner = ? ORDER BY note_id", (owner,)
        ).fetchall()
        return [str(row[0]) for row in rows]

    def notes(self, owner: str) -> list[dict[str, str]]:
        rows = self.conn.execute(
            "SELECT note_id, text FROM notes WHERE owner = ? ORDER BY note_id", (owner,)
        ).fetchall()
        return [{"note_id": str(r[0]), "text": str(r[1])} for r in rows]

    def put_note(self, owner: str, note_id: str, text: str) -> bool:
        """Create or replace; True when the note is new."""
        created = self.note(owner, note_id) is None
        self.conn.execute(
            "INSERT INTO notes (owner, note_id, text) VALUES (?, ?, ?)"
            " ON CONFLICT (owner, note_id) DO UPDATE SET text = excluded.text",
            (owner, note_id, text),
        )
        return created

    def delete_note(self, owner: str, note_id: str) -> bool:
        cur = self.conn.execute(
            "DELETE FROM notes WHERE owner = ? AND note_id = ?", (owner, note_id)
        )
        return cur.rowcount == 1

    # -- personal setting --------------------------------------------------

    def setting(self, owner: str, default: bool) -> tuple[bool, int]:
        """``(value, version)``; version 0 while the person chose nothing."""
        row = self.conn.execute(
            "SELECT announce, version FROM settings WHERE owner = ?", (owner,)
        ).fetchone()
        return (default, 0) if row is None else (bool(row[0]), int(row[1]))

    def put_setting(self, owner: str, value: bool, version: int) -> None:
        self.conn.execute(
            "INSERT INTO settings (owner, announce, version) VALUES (?, ?, ?)"
            " ON CONFLICT (owner) DO UPDATE SET announce = excluded.announce,"
            " version = excluded.version",
            (owner, int(value), version),
        )

    def erase_person(self, owner: str) -> int:
        notes = self.conn.execute("DELETE FROM notes WHERE owner = ?", (owner,)).rowcount
        self.conn.execute("DELETE FROM settings WHERE owner = ?", (owner,))
        return int(notes)

    # -- event outbox ------------------------------------------------------

    def queue_event(self, body: Mapping[str, Any]) -> None:
        self.conn.execute(
            "INSERT INTO event_outbox (webhook_id, created_at, body) VALUES (?, ?, ?)",
            (
                f"msg_{uuid.uuid4().hex}",
                int(time.time()),
                json.dumps(body, separators=(",", ":"), ensure_ascii=False),
            ),
        )

    def next_event(self) -> tuple[int, str, str] | None:
        row = self.conn.execute(
            "SELECT id, webhook_id, body FROM event_outbox ORDER BY id LIMIT 1"
        ).fetchone()
        return None if row is None else (int(row[0]), str(row[1]), str(row[2]))

    def drop_event(self, event_id: int) -> None:
        self.conn.execute("DELETE FROM event_outbox WHERE id = ?", (event_id,))
