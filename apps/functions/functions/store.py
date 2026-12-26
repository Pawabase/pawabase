"""What the service remembers, in one SQLite file: the functions, the values they are given, and their latest runs."""

from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sillo.helpers.crypto import decrypt, derive_key, encrypt


SCHEMA = """
CREATE TABLE IF NOT EXISTS functions (name TEXT PRIMARY KEY, source TEXT NOT NULL, code TEXT NOT NULL, access TEXT NOT NULL DEFAULT 'key',
    version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, deployed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS vals (name TEXT PRIMARY KEY, sealed TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY AUTOINCREMENT, function TEXT NOT NULL, at TEXT NOT NULL, method TEXT NOT NULL, path TEXT NOT NULL,
    status INTEGER NOT NULL, failed INTEGER NOT NULL, ms REAL NOT NULL, logs TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS runs_by_function ON runs (function, id);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


class Store:
    def __init__(self, folder: str, secret: str, *, keep_runs: int) -> None:
        Path(folder).mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(Path(folder) / "functions.db", check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        self.lock = threading.Lock()
        self.key = base64.urlsafe_b64encode(derive_key(secret, salt=b"pawabase:functions:v1", iterations=200_000)[0])
        self.keep_runs = keep_runs
        #: The values, opened. Read on every call, so kept in memory; only this process writes them.
        self._values: dict[str, str] | None = None
        self._deployed: dict[str, dict[str, Any]] = {}

    def _run(self, sql: str, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(row) for row in self.db.execute(sql, args).fetchall()]

    async def sql(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        return await asyncio.to_thread(self._run, sql, args)

    def close(self) -> None:
        with self.lock:
            self.db.close()

    # ── functions ──

    async def functions(self) -> list[dict[str, Any]]:
        since = (datetime.now(UTC) - timedelta(days=1)).isoformat(timespec="milliseconds")
        return await self.sql(
            "SELECT f.name, f.access, f.version, f.created_at, f.deployed_at, count(r.id) AS calls, coalesce(sum(r.failed), 0) AS failures, avg(r.ms) AS ms, "
            "(SELECT max(at) FROM runs WHERE function = f.name) AS last_run "
            "FROM functions f LEFT JOIN runs r ON r.function = f.name AND r.at > ? GROUP BY f.name ORDER BY f.name", since,
        )  # fmt: skip

    async def function(self, name: str) -> dict[str, Any] | None:
        """One function as it is deployed. Kept in memory until it changes."""
        if name not in self._deployed:
            rows = await self.sql("SELECT * FROM functions WHERE name = ?", name)
            if not rows:
                return None
            self._deployed[name] = rows[0]
        return self._deployed[name]

    async def create(self, name: str, source: str, code: str, access: str) -> bool:
        """False when the name is taken."""
        made = await self.sql(
            "INSERT INTO functions (name, source, code, access, created_at, deployed_at) VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING name",
            name, source, code, access, now(), now(),
        )  # fmt: skip
        return bool(made)

    async def deploy(self, name: str, source: str, code: str) -> None:
        await self.sql("UPDATE functions SET source = ?, code = ?, version = version + 1, deployed_at = ? WHERE name = ?", source, code, now(), name)
        self._deployed.pop(name, None)

    async def allow(self, name: str, access: str) -> None:
        await self.sql("UPDATE functions SET access = ? WHERE name = ?", access, name)
        self._deployed.pop(name, None)

    async def delete(self, name: str) -> None:
        await self.sql("DELETE FROM functions WHERE name = ?", name)
        await self.sql("DELETE FROM runs WHERE function = ?", name)
        self._deployed.pop(name, None)

    # ── values ──

    async def values(self) -> dict[str, str]:
        if self._values is None:
            self._values = {row["name"]: decrypt(row["sealed"], self.key) for row in await self.sql("SELECT name, sealed FROM vals")}
        return self._values

    async def value_names(self) -> list[dict[str, Any]]:
        return await self.sql("SELECT name, updated_at FROM vals ORDER BY name")

    async def set_value(self, name: str, value: str) -> None:
        await self.sql("INSERT INTO vals VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE SET sealed = excluded.sealed, updated_at = excluded.updated_at",
                       name, encrypt(value, self.key), now())  # fmt: skip
        self._values = None

    async def delete_value(self, name: str) -> None:
        await self.sql("DELETE FROM vals WHERE name = ?", name)
        self._values = None

    # ── runs ──

    async def record(self, function: str, method: str, path: str, status: int, failed: bool, ms: float, logs: list[list[str]]) -> None:
        made = await self.sql(
            "INSERT INTO runs (function, at, method, path, status, failed, ms, logs) VALUES (?, ?, ?, ?, ?, ?, ?, ?) RETURNING id",
            function, now(), method, path[:500], status, int(failed), round(ms, 1), json.dumps(logs),
        )  # fmt: skip
        if made[0]["id"] % 100 == 0:
            await self.sql("DELETE FROM runs WHERE id <= ?", made[0]["id"] - self.keep_runs)

    async def runs(self, function: str, *, failed: bool | None, limit: int) -> list[dict[str, Any]]:
        only = "" if failed is None else f" AND failed = {int(failed)}"
        rows = await self.sql(f"SELECT * FROM runs WHERE function = ?{only} ORDER BY id DESC LIMIT ?", function, limit)
        return [{**row, "failed": bool(row["failed"]), "logs": json.loads(row["logs"])} for row in rows]
