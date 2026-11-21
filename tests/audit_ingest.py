"""Test doubles for the audit writer: a fake ingest and an async SQLite connection."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager, closing, contextmanager
from pathlib import Path
from typing import Any

from papaia_kit.audit.transport import IngestError


class FakeIngest:
    """In-memory ``POST /v1/ingest``: one store per source, deduplicated by ``source_seq``.

    ``fail`` makes the next calls raise before anything is stored, ``lose_ack``
    stores the batch and then raises (the acknowledgement never reaches the
    writer), ``ack_limit`` acknowledges only the first rows of each batch and
    ``reply`` replaces the response body.
    """

    def __init__(self) -> None:
        self.stored: dict[int, dict[str, Any]] = {}
        self.order: list[int] = []
        self.calls: list[list[int]] = []
        self.fail = 0
        self.lose_ack = 0
        self.ack_limit: int | None = None
        self.reply: bytes | None = None
        self._next_seq = 1000

    def send(self, body: bytes) -> bytes:
        if self.fail:
            self.fail -= 1
            raise IngestError("unreachable")
        rows = [json.loads(line) for line in body.decode("utf-8").splitlines()]
        sent = [row["source_seq"] for row in rows]
        self.calls.append(sent)
        acknowledged: list[dict[str, int]] = []
        for row in rows[: self.ack_limit]:
            seq = self._store(row)
            acknowledged.append({"source_seq": row["source_seq"], "seq": seq})
        if self.lose_ack:
            self.lose_ack -= 1
            raise IngestError("unreachable")
        if self.reply is not None:
            return self.reply
        return json.dumps({"acknowledged": acknowledged}).encode("utf-8")

    def _store(self, row: dict[str, Any]) -> int:
        source_seq = row["source_seq"]
        if source_seq not in self.stored:
            self._next_seq += 1
            self.stored[source_seq] = {**row, "seq": self._next_seq}
            self.order.append(source_seq)
        return int(self.stored[source_seq]["seq"])


class AsyncFakeIngest:
    """The fake ingest behind the async transport interface."""

    def __init__(self, ingest: FakeIngest) -> None:
        self.ingest = ingest

    async def send(self, body: bytes) -> bytes:
        return self.ingest.send(body)


def sqlite_connect(path: Path) -> Any:
    """Connection factory for the writer's own delivery transactions."""

    @contextmanager
    def connect() -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(path)) as conn:
            yield conn

    return connect


class AsyncSqliteResult:
    def __init__(self, result: Any) -> None:
        self._result = result

    async def fetchone(self) -> Any:
        return self._result.fetchone()

    async def fetchall(self) -> list[Any]:
        return list(self._result.fetchall())


class AsyncSqliteConnection:
    """The async connection shape of aiosqlite and psycopg, over a plain sqlite3 connection."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.raw = conn

    async def execute(self, sql: str, params: Sequence[Any] = ()) -> AsyncSqliteResult:
        return AsyncSqliteResult(self.raw.execute(sql, params))

    async def commit(self) -> None:
        self.raw.commit()

    async def rollback(self) -> None:
        self.raw.rollback()


def async_sqlite_connect(path: Path) -> Any:
    @asynccontextmanager
    async def connect() -> AsyncIterator[AsyncSqliteConnection]:
        with closing(sqlite3.connect(path)) as conn:
            yield AsyncSqliteConnection(conn)

    return connect
