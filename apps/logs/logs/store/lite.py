"""The log service's database when the project is on SQLite: one file, ``logs.db``, next to the project's others.

It answers the calls of an ``asyncpg`` pool that this service makes, so collecting, reading and watching are written once. Statements are written
for Postgres; :func:`spell` changes the few things SQLite says differently, and :data:`COLUMNS` turns stored text back into what Postgres returns.

The file is the logs' own: writing a burst of requests never makes someone's data wait.
"""

from __future__ import annotations

import asyncio
import contextlib
import fcntl
import json
import math
import re
import sqlite3
from collections.abc import AsyncIterator, Iterable, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

import aiosqlite
from gatekit.sqlite.address import Address, is_sqlite
from gatekit.sqlite.connection import connect, on
from gatekit.sqlite.translate import translate
from gatekit.sqlite.values import bind, parse_moment

__all__ = ["Connection", "Pool", "is_sqlite", "only_one", "open_pool", "spell"]
#: Connections kept open: one writes while others read. Each has a thread and a small cache.
MOST = 3
SPELLINGS = (
    (re.compile(r"extract\(epoch FROM (\w+)\)"), r"unixepoch(\1)"),
    (re.compile(r"= ANY\((\?\d+)\)"), r"IN (SELECT value FROM json_each(\1))"),
    (re.compile(r"ILIKE (\?\d+)"), r"LIKE \1 ESCAPE '\\'"),  # LIKE ignores case on these connections
    (re.compile(r"\blat\[(\d+)\]"), r"lat\1"),
    (re.compile(r"\(array_agg\((\w+) (ORDER BY .+?)\)\)\[1\]"), r"json_group_array(\1 \2)->>0"),
    (re.compile(r"percentile_cont\(([\d.]+)\) WITHIN GROUP \(ORDER BY \((.+?)\)\)"), r"percentile(\2, \1)"),
    (re.compile(r"\bARRAY\[([^\]]*)\]"), r"json_array(\1)"),
    (re.compile(r"\barray_agg\("), "json_group_array("),
    (re.compile(r"\bgreatest\("), "max("),
    (re.compile(r"\bctid\b"), "rowid"),
)
#: What a column of this name holds, wherever it is read.
COLUMNS = {
    **dict.fromkeys(("ts", "bucket", "at", "last", "first_seen", "last_seen", "resolved_at", "regressed_at", "created_at", "opened_at", "closed_at",
                     "muted_until", "last_fired", "next_at", "sent_at", "failed_at"), parse_moment),
    **dict.fromkeys(("enabled", "delivered"), bool),
    **dict.fromkeys(("lat", "countries", "sources"), json.loads),
}  # fmt: skip


@lru_cache(maxsize=512)
def spell(sql: str) -> str:
    sql = translate(sql)
    for found, said in SPELLINGS:
        sql = found.sub(said, sql)
    return sql


class Percentile:
    """``percentile_cont``: the value a share of the way through the sorted ones, between the two nearest."""

    def __init__(self) -> None:
        self.values: list[float] = []
        self.share = 0.5

    def step(self, value: float | None, share: float) -> None:
        self.share = share
        if value is not None:
            self.values.append(float(value))

    def finalize(self) -> float | None:
        if not self.values:
            return None
        self.values.sort()
        at = self.share * (len(self.values) - 1)
        low, high = self.values[math.floor(at)], self.values[math.ceil(at)]
        return low + (high - low) * (at - math.floor(at))


def _set_up(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA case_sensitive_like=OFF").close()
    connection.create_aggregate("percentile", 2, Percentile)  # type: ignore[arg-type]


def _value(value: Any) -> Any:
    return json.dumps([bind(item) for item in value]) if isinstance(value, (list, tuple)) else bind(value)


def _run(connection: sqlite3.Connection, sql: str, values: list[Any]) -> tuple[list[dict[str, Any]], int]:
    cursor = connection.execute(sql, values)
    try:
        names = [column[0] for column in cursor.description or ()]
        decode = [(name, COLUMNS[name]) for name in names if name in COLUMNS]
        rows = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
        for row in rows:
            for name, read in decode:
                if row[name] is not None:
                    row[name] = read(row[name])
        return rows, cursor.rowcount if cursor.rowcount >= 0 else len(rows)
    finally:
        cursor.close()


def _many(connection: sqlite3.Connection, sql: str, rows: list[list[Any]]) -> None:
    connection.executemany(sql, rows).close()


class Connection:
    def __init__(self, raw: aiosqlite.Connection) -> None:
        self.raw = raw

    async def _do(self, sql: str, args: Sequence[Any]) -> tuple[list[dict[str, Any]], int]:
        return await on(self.raw, _run, spell(sql), [_value(arg) for arg in args])

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        return (await self._do(sql, args))[0]

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        rows = await self.fetch(sql, *args)
        return rows[0] if rows else None

    async def fetchval(self, sql: str, *args: Any) -> Any:
        row = await self.fetchrow(sql, *args)
        return next(iter(row.values())) if row else None

    async def execute(self, sql: str, *args: Any) -> str:
        """What was done and to how many rows, as Postgres says it: ``DELETE 12``."""
        _, count = await self._do(sql, args)
        return f"{sql.split(None, 1)[0].upper()} {count}"

    async def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        async with contextlib.nullcontext() if self.raw.in_transaction else self.transaction():
            await on(self.raw, _many, spell(sql), [[_value(value) for value in row] for row in rows])

    async def copy_records_to_table(self, table: str, *, records: Iterable[Sequence[Any]], columns: Sequence[str]) -> None:
        await self.executemany(f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join(f'${i}' for i in range(1, len(columns) + 1))})", records)

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        await self.raw.execute("BEGIN IMMEDIATE")  # takes the write lock now: later it could be refused with no way to wait
        try:
            yield
        except BaseException:
            await self.raw.rollback()
            raise
        await self.raw.commit()


class Pool:
    def __init__(self, address: Address) -> None:
        self.address = address
        self.idle: list[Connection] = []
        self.free = asyncio.Semaphore(MOST)

    async def _open(self) -> Connection:
        raw = await connect(self.address)
        await on(raw, _set_up)
        return Connection(raw)

    @contextlib.asynccontextmanager
    async def acquire(self) -> AsyncIterator[Connection]:
        async with self.free:
            conn = self.idle.pop() if self.idle else await self._open()
            try:
                yield conn
            finally:
                self.idle.append(conn)

    async def fetch(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        async with self.acquire() as conn:
            return await conn.fetch(sql, *args)

    async def fetchrow(self, sql: str, *args: Any) -> dict[str, Any] | None:
        async with self.acquire() as conn:
            return await conn.fetchrow(sql, *args)

    async def fetchval(self, sql: str, *args: Any) -> Any:
        async with self.acquire() as conn:
            return await conn.fetchval(sql, *args)

    async def execute(self, sql: str, *args: Any) -> str:
        async with self.acquire() as conn:
            return await conn.execute(sql, *args)

    async def close(self) -> None:
        while self.idle:
            await self.idle.pop().raw.close()


def open_pool(url: str) -> Pool:
    return Pool(Address.parse(url, schema="logs"))


async def used_mb(conn: Connection) -> float:
    """How much of the file holds something. Space that deleted rows left is used again before the file grows."""
    pages, free, size = [await conn.fetchval(f"PRAGMA {name}") for name in ("page_count", "freelist_count", "page_size")]
    return (pages - free) * size / 1024 / 1024


@contextlib.asynccontextmanager
async def only_one(folder: Path) -> AsyncIterator[None]:
    """Wait to be the only process doing the background work. The lock goes with the process, however it ends."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "logs.lock", "w") as handle:  # noqa: ASYNC230 - an empty file
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                await asyncio.sleep(1)
        yield

