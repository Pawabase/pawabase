"""Functions as they are deployed, and the deploys that can be gone back to."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from functions.common.clock import hours_ago, now
from functions.deploy.build import Built
from functions.store.database import Database, Row, read
from functions.store.schema import KEEP_CURRENT

#: How many deploys of a function can be gone back to.
VERSIONS_KEPT = 30


class Definitions:
    def __init__(self, db: Database) -> None:
        self.db = db
        #: Read on every call, so kept in memory; only this process writes them.
        self._deployed: dict[str, Row] = {}

    def forget(self) -> None:
        """Read what is deployed again the next time."""
        self._deployed.clear()

    async def all(self) -> list[Row]:
        """Every function without its code, with its last day and how much starts it."""
        rows = await self.db.sql(
            """
            SELECT f.name, f.access, f.roles, f.version, f.created_at, f.deployed_at,
                count(r.id) AS calls, coalesce(sum(r.failed), 0) AS failures, avg(r.ms) AS ms,
                (SELECT max(at) FROM runs WHERE function = f.name) AS last_run,
                (SELECT count(*) FROM triggers t WHERE t.function = f.name AND t.kind = 'event') AS events,
                (SELECT count(*) FROM triggers t WHERE t.function = f.name AND t.kind = 'schedule') AS schedules,
                (SELECT count(*) FROM incoming i WHERE i.function = f.name) AS webhooks
            FROM functions f LEFT JOIN runs r ON r.function = f.name AND r.at > ?
            GROUP BY f.name ORDER BY f.name
            """,
            hours_ago(24),
        )
        return [read(row, written=["roles"]) for row in rows]

    async def any(self) -> bool:
        return bool(await self.db.sql("SELECT 1 FROM functions LIMIT 1"))

    async def get(self, name: str) -> Row | None:
        """One function as it is deployed. Kept in memory until it changes."""
        if name not in self._deployed:
            rows = await self.db.sql("SELECT * FROM functions WHERE name = ?", name)
            if not rows:
                return None
            self._deployed[name] = read(rows[0], written=["packages", "lock", "roles"], flags=["admin", "sql"])
        return self._deployed[name]

    async def create(self, name: str, source: str, built: Built, access: str) -> bool:
        """False when the name is taken."""

        def work(db: sqlite3.Connection) -> bool:
            made = db.execute(
                """
                INSERT INTO functions (name, source, code, packages, lock, access, created_at, deployed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING name
                """,
                (name, source, built.code, json.dumps(built.packages), json.dumps(built.lock), access, now(), now()),
            ).fetchall()
            db.execute(f"{KEEP_CURRENT} WHERE name = ?", (name,))
            return bool(made)

        return await self.db.together(work)

    async def deploy(self, name: str, source: str, built: Built, back_to: int | None = None) -> None:
        """Put new code in place as the next version. *back_to* is the earlier version it was taken from, if any."""

        def work(db: sqlite3.Connection) -> None:
            made = db.execute(
                """
                UPDATE functions SET source = ?, code = ?, packages = ?, lock = ?, version = version + 1, deployed_at = ?
                WHERE name = ? RETURNING version
                """,
                (source, built.code, json.dumps(built.packages), json.dumps(built.lock), now(), name),
            ).fetchone()
            if made is None:  # deleted in the meantime
                return
            version = made["version"]
            db.execute(f"{KEEP_CURRENT} WHERE name = ?", (name,))
            db.execute("UPDATE versions SET back_to = ? WHERE function = ? AND version = ?", (back_to, name, version))
            db.execute("DELETE FROM versions WHERE function = ? AND version <= ?", (name, version - VERSIONS_KEPT))

        await self.db.together(work)
        self._deployed.pop(name, None)

    async def allow(self, name: str, changes: dict[str, Any]) -> None:
        """Who may call it (``access``, ``roles``) and what it may do (``admin``, ``sql``)."""
        for column in ("access", "roles", "admin", "sql"):
            if column in changes:
                value = json.dumps(changes[column]) if column == "roles" else changes[column]
                await self.db.sql(f"UPDATE functions SET {column} = ? WHERE name = ?", value, name)
        self._deployed.pop(name, None)

    async def delete(self, name: str) -> None:
        """The function with its versions, runs, triggers and queued work."""

        def work(db: sqlite3.Connection) -> None:
            db.execute("DELETE FROM functions WHERE name = ?", (name,))
            for table in ("versions", "runs", "triggers"):
                db.execute(f"DELETE FROM {table} WHERE function = ?", (name,))
            db.execute("DELETE FROM jobs WHERE kind = 'function' AND target = ?", (name,))

        await self.db.together(work)
        self._deployed.pop(name, None)

    async def versions(self, name: str) -> list[Row]:
        """Its latest deploys, newest first, without their code."""
        rows = await self.db.sql(
            "SELECT version, at, back_to, packages, length(source) AS size FROM versions WHERE function = ? ORDER BY version DESC", name
        )
        return [read(row, written=["packages"]) for row in rows]

    async def version(self, name: str, version: int) -> Row | None:
        rows = await self.db.sql("SELECT * FROM versions WHERE function = ? AND version = ?", name, version)
        return read(rows[0], written=["packages", "lock"]) if rows else None
