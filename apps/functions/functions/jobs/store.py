"""The queue: one row for each piece of work, from the moment it is asked for until long after it is done."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

from functions.common.clock import now
from functions.store.database import Database, Row, read

#: States in which something is still to be done.
OPEN = "state IN ('waiting', 'running')"


class Jobs:
    def __init__(self, db: Database, *, keep: int) -> None:
        self.db, self.keep = db, keep

    # ── adding ──

    def add(self, db: sqlite3.Connection, job: dict[str, Any]) -> int:
        """Queue *job* as part of a transaction, together with what it is about."""
        made = db.execute(
            """
            INSERT INTO jobs (kind, target, started_by, trigger_id, event_id, event_type, body, depth, due, received_id, again_of, by_hand,
                created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
            """,
            (
                *(job["kind"], job["target"], job["started_by"], job.get("trigger_id"), job.get("event_id"), job.get("event_type") or ""),
                *(json.dumps(job["body"], default=str), job.get("depth", 0), job.get("due") or time.time()),
                *(job.get("received_id"), job.get("again_of"), int(job.get("by_hand", False)), now()),
            ),
        ).fetchone()
        if made["id"] % 200 == 0:
            db.execute("DELETE FROM jobs WHERE id <= ? AND state NOT IN ('waiting', 'running')", (made["id"] - self.keep,))
            db.execute("DELETE FROM tries WHERE job_id NOT IN (SELECT id FROM jobs)")
        return made["id"]

    async def queue(self, job: dict[str, Any]) -> int:
        return await self.db.together(lambda db: self.add(db, job))

    async def fire(self, trigger: Row, *, late: bool, next_at: float) -> bool:
        """A schedule's time has come: queue its run and write down when it is next.

        False when it is skipped, because it is too *late* or its last run is still going. That is written down as well.
        """
        job = {
            "kind": "function",
            "target": trigger["function"],
            "started_by": "schedule",
            "trigger_id": trigger["id"],
            "body": trigger["data"],
        }

        def write(db: sqlite3.Connection) -> bool:
            busy = db.execute(f"SELECT 1 FROM jobs WHERE trigger_id = ? AND {OPEN} LIMIT 1", (trigger["id"],)).fetchone()
            queued = not late and not busy
            id_ = self.add(db, job)
            if queued:
                db.execute("UPDATE triggers SET next_at = ?, last_at = ? WHERE id = ?", (next_at, time.time(), trigger["id"]))
            else:
                why = "Its last run was still going." if busy else "Functions was not running when it was due."
                db.execute("UPDATE jobs SET state = 'skipped', error = ?, finished_at = ? WHERE id = ?", (why, now(), id_))
                db.execute("UPDATE triggers SET next_at = ? WHERE id = ?", (next_at, trigger["id"]))
            return queued

        return await self.db.together(write)

    # ── doing ──

    async def next_due(self) -> float | None:
        """When there is something to do next: queued work, or a schedule."""
        rows = await self.db.sql(
            """
            SELECT min(at) AS at FROM (
                SELECT min(due) AS at FROM jobs WHERE state = 'waiting'
                UNION ALL SELECT min(next_at) FROM triggers WHERE kind = 'schedule' AND enabled = 1
            )
            """
        )
        return rows[0]["at"]

    async def take(self, kind: str, count: int, each: int = 1000) -> list[Row]:
        """Up to *count* pieces of queued work that are due, now marked as running.

        No more than *each* run for one target, so one that is slow keeps no other waiting.
        """
        if count < 1:
            return []
        rows = await self.db.sql(
            """
            UPDATE jobs SET state = 'running', attempts = attempts + 1 WHERE id IN (
                SELECT id FROM (
                    SELECT id, due, row_number() OVER (PARTITION BY target ORDER BY due)
                        + (SELECT count(*) FROM jobs r WHERE r.kind = j.kind AND r.target = j.target AND r.state = 'running') AS n
                    FROM jobs j WHERE state = 'waiting' AND kind = ? AND due <= ?
                )
                WHERE n <= ? ORDER BY due LIMIT ?
            ) RETURNING *
            """,
            *(kind, time.time(), each, count),
        )
        return [read(row, written=["body"]) for row in rows]

    async def finish(self, id_: int, *, state: str, status: int | None, error: str | None, ms: float, due: float | None = None) -> None:
        """Write down how a try went. With *state* ``waiting`` it is tried again when it is *due*."""
        finished = None if state == "waiting" else now()
        await self.db.sql(
            "UPDATE jobs SET state = ?, status = ?, error = ?, ms = ?, finished_at = ?, due = coalesce(?, due) WHERE id = ?",
            *(state, status, (error or "")[:2000] or None, round(ms, 1), finished, due, id_),
        )

    async def recover(self) -> int:
        """Work that was running when the service stopped is done again."""
        return len(await self.db.sql("UPDATE jobs SET state = 'waiting', due = ? WHERE state = 'running' RETURNING id", time.time()))

    async def change_waiting(self, id_: int, kind: str, **changes: Any) -> bool:
        """False when it is not waiting (any more)."""
        assignments = ", ".join(f"{column} = ?" for column in changes)
        rows = await self.db.sql(
            f"UPDATE jobs SET {assignments} WHERE id = ? AND kind = ? AND state = 'waiting' RETURNING id", *changes.values(), id_, kind
        )
        return bool(rows)

    # ── reading ──

    async def latest(self, *, limit: int, before: int | None = None, **only: Any) -> list[Row]:
        """Newest first, of those whose columns are as *only* says."""
        asked = {f"{column} = ?": value for column, value in only.items()} | {"id < ?": before}
        asked = {condition: value for condition, value in asked.items() if value is not None}
        where = " AND ".join(asked) or "1"
        rows = await self.db.sql(f"SELECT * FROM jobs WHERE {where} ORDER BY id DESC LIMIT ?", *asked.values(), limit)
        return [read(row, written=["body"]) for row in rows]

    async def get(self, id_: int, kind: str) -> Row | None:
        rows = await self.latest(limit=1, id=id_, kind=kind)
        return rows[0] if rows else None

    async def waiting(self, kind: str | None = None) -> int:
        return (await self.db.sql("SELECT count(*) AS n FROM jobs WHERE state = 'waiting' AND (? IS NULL OR kind = ?)", kind, kind))[0]["n"]
