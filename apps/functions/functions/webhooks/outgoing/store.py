"""The addresses that are told about events, and every try to reach them."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

from functions.common.clock import hours_ago, now
from functions.store.database import Database, Row, read

#: A new secret is used beside the old one for a day, so the receiver can change over without missing a message.
OVERLAP = 24 * 3600
#: An address nobody answered at for this long, over at least so many tries, is turned off.
DEAD, DEAD_TRIES = 3 * 24 * 3600, 10
GONE = "The address answered that it wants no more messages (410)."
SILENT = "Nothing it was sent in three days arrived."


class Outgoing:
    def __init__(self, db: Database) -> None:
        self.db = db
        #: Looked at for every event, so kept in memory; only this process writes them.
        self._listening: list[Row] | None = None

    def forget(self) -> None:
        self._listening = None

    # ── reading ──

    async def all(self) -> list[Row]:
        """Every webhook with its last day."""
        rows = await self.db.sql(
            """
            SELECT w.*, count(j.id) AS sent, coalesce(sum(j.state = 'failed'), 0) AS failed,
                coalesce(sum(j.state = 'waiting' AND j.attempts > 0), 0) AS retrying,
                (SELECT max(created_at) FROM jobs WHERE kind = 'webhook' AND target = w.name) AS last_at
            FROM webhooks w LEFT JOIN jobs j ON j.kind = 'webhook' AND j.target = w.name AND j.created_at > ?
            GROUP BY w.name ORDER BY w.name
            """,
            hours_ago(24),
        )
        return [read(row, written=["events"], flags=["enabled"]) for row in rows]

    async def get(self, name: str) -> Row | None:
        rows = await self.db.sql("SELECT * FROM webhooks WHERE name = ?", name)
        return read(rows[0], written=["events"], flags=["enabled"]) if rows else None

    async def listening(self) -> list[Row]:
        """The ones that are on, with the events they want."""
        if self._listening is None:
            rows = await self.db.sql("SELECT name, events FROM webhooks WHERE enabled = 1")
            self._listening = [read(row, written=["events"]) for row in rows]
        return self._listening

    def headers(self, webhook: Row) -> dict[str, str]:
        return json.loads(self.db.open(webhook["headers"])) if webhook["headers"] else {}

    def secrets(self, webhook: Row) -> list[str]:
        """What a message is signed with: the secret, and the one before it while that still counts."""
        old = [webhook["old_sealed"]] if webhook["old_sealed"] and (webhook["old_until"] or 0) > time.time() else []
        return [self.db.open(sealed) for sealed in (webhook["sealed"], *old)]

    # ── writing ──

    async def add(self, name: str, url: str, events: list[str], secret: str, headers: dict[str, str], enabled: bool) -> bool:
        """False when the name is taken."""
        made = await self.db.sql(
            """
            INSERT INTO webhooks (name, url, events, sealed, headers, enabled, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING name
            """,
            *(name, url, json.dumps(events), self.db.seal(secret), self._sealed_headers(headers), int(enabled), now()),
        )
        self.forget()
        return bool(made)

    async def change(self, name: str, changes: dict[str, Any]) -> None:
        columns = {**changes}
        if "events" in columns:
            columns["events"] = json.dumps(columns["events"])
        if "headers" in columns:
            columns["headers"] = self._sealed_headers(columns["headers"])
        if columns.get("enabled") or "url" in columns:  # another chance
            columns |= {"failing_since": None, "failures": 0, "off_reason": None}
        if columns:
            assignments = ", ".join(f"{column} = ?" for column in columns)
            await self.db.sql(f"UPDATE webhooks SET {assignments} WHERE name = ?", *columns.values(), name)
        self.forget()

    async def replace_secret(self, name: str, secret: str, *, overlap: bool) -> float | None:
        """Until when the old one is used as well."""
        until = time.time() + OVERLAP if overlap else None
        await self.db.sql(
            "UPDATE webhooks SET old_sealed = CASE WHEN ? THEN sealed END, old_until = ?, sealed = ? WHERE name = ?",
            *(overlap, until, self.db.seal(secret), name),
        )
        return until

    async def delete(self, name: str) -> None:
        """The webhook and everything it was sent."""

        def work(db: sqlite3.Connection) -> None:
            db.execute("DELETE FROM webhooks WHERE name = ?", (name,))
            db.execute("DELETE FROM tries WHERE job_id IN (SELECT id FROM jobs WHERE kind = 'webhook' AND target = ?)", (name,))
            db.execute("DELETE FROM jobs WHERE kind = 'webhook' AND target = ?", (name,))

        await self.db.together(work)
        self.forget()

    def _sealed_headers(self, headers: dict[str, str]) -> str:
        return self.db.seal(json.dumps(headers)) if headers else ""

    # ── tries ──

    async def tries(self, job_id: int) -> list[Row]:
        return await self.db.sql("SELECT at, status, error, answer, ms FROM tries WHERE job_id = ? ORDER BY id", job_id)

    async def tried(self, job: Row, *, status: int | None, error: str | None, said: str, ms: float) -> bool:
        """Write down one try. True when the webhook was turned off because of it."""
        name, at, gone = job["target"], time.time(), status == 410

        def work(db: sqlite3.Connection) -> bool:
            db.execute(
                "INSERT INTO tries (job_id, at, status, error, answer, ms) VALUES (?, ?, ?, ?, ?, ?)",
                (job["id"], now(), status, error, said[:4000], round(ms, 1)),
            )
            if error is None:
                db.execute("UPDATE webhooks SET failing_since = NULL, failures = 0 WHERE name = ? AND failures > 0", (name,))
                return False
            row = db.execute(
                """
                UPDATE webhooks SET failing_since = coalesce(failing_since, ?), failures = failures + 1
                WHERE name = ? RETURNING failing_since, failures
                """,
                (at, name),
            ).fetchone()
            dead = row is not None and row["failures"] >= DEAD_TRIES and at - row["failing_since"] >= DEAD
            if dead or gone:
                db.execute("UPDATE webhooks SET enabled = 0, off_reason = ? WHERE name = ?", (GONE if gone else SILENT, name))
            return dead or gone

        off = await self.db.together(work)
        if off:
            self.forget()
        return off
