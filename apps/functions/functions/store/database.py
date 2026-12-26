"""The way to the file: SQL off the event loop, transactions, and sealing what must not be readable in it."""

from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
import threading
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from sillo.helpers.crypto import decrypt, derive_key, encrypt

from functions.store.schema import prepare

Row = dict[str, Any]


class Database:
    def __init__(self, folder: str, secret: str) -> None:
        Path(folder).mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(Path(folder) / "functions.db", check_same_thread=False, isolation_level=None)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=NORMAL")
        self.connection.execute("PRAGMA cache_size=-4000")
        prepare(self.connection)
        self._lock = threading.Lock()
        self._key = base64.urlsafe_b64encode(derive_key(secret, salt=b"pawabase:functions:v1", iterations=200_000)[0])

    async def sql(self, sql: str, *args: Any) -> list[Row]:
        return await asyncio.to_thread(self._sql, sql, args)

    async def together[T](self, work: Callable[[sqlite3.Connection], T]) -> T:
        """Run *work* in one transaction."""
        return await asyncio.to_thread(self._together, work)

    def close(self) -> None:
        with self._lock:
            self.connection.close()

    def seal(self, value: str) -> str:
        return encrypt(value, self._key)

    def open(self, sealed: str) -> str:
        return decrypt(sealed, self._key)

    def _sql(self, sql: str, args: tuple[Any, ...]) -> list[Row]:
        with self._lock:
            return [dict(row) for row in self.connection.execute(sql, args).fetchall()]

    def _together[T](self, work: Callable[[sqlite3.Connection], T]) -> T:
        with self._lock:
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                made = work(self.connection)
            except BaseException:
                self.connection.execute("ROLLBACK")
                raise
            self.connection.execute("COMMIT")
            return made


def read(row: Row, *, written: Iterable[str] = (), flags: Iterable[str] = ()) -> Row:
    """*row* with the columns kept as JSON (*written*) and as 0 or 1 (*flags*) turned back into what they stand for."""
    return {**row, **{name: json.loads(row[name]) for name in written}, **{name: bool(row[name]) for name in flags}}


def per_step(column: str) -> str:
    """SQL for the start of the bar a time falls in. Takes the seconds of one bar, twice."""
    return f"CAST(strftime('%s', {column}) AS INTEGER) / ? * ?"
