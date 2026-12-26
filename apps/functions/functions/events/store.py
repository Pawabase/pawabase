"""The latest events, each written down together with the work it starts."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

from functions.common.clock import now
from functions.jobs.store import Jobs
from functions.store.database import Database, Row, read

#: The longest data of an event that is kept whole.
DATA_KEPT = 16_000


class Events:
    def __init__(self, db: Database, jobs: Jobs, *, keep: int) -> None:
        self.db, self.jobs, self.keep = db, jobs, keep

    async def take(self, event: dict[str, Any], work: list[dict[str, Any]], note: str | None) -> bool:
        """Write down *event* and queue the *work* it starts, together. False when it was here before."""
        data = json.dumps(event.get("data"), default=str)
        if len(data) > DATA_KEPT:
            data = json.dumps({"cut": data[:DATA_KEPT]})
        source, at = str(event.get("source") or ""), event.get("time") or now()

        def write(db: sqlite3.Connection) -> bool:
            made = db.execute(
                """
                INSERT INTO events (id, type, source, actor, subject, at, data, started, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING n
                """,
                (event["id"], event["type"], source, event.get("actor"), event.get("subject"), at, data, len(work), note),
            ).fetchone()
            if made is None:
                return False
            for job in work:
                self.jobs.add(db, job)
                if job.get("trigger_id"):
                    db.execute("UPDATE triggers SET last_at = ? WHERE id = ?", (time.time(), job["trigger_id"]))
            if made["n"] % 200 == 0:
                db.execute("DELETE FROM events WHERE n <= ?", (made["n"] - self.keep,))
            return True

        return await self.db.together(write)

    async def latest(self, *, like: str | None, started: bool | None, limit: int) -> list[Row]:
        """Newest first. *like* is a pattern of names; *started* only those that did, or did not, start something."""
        where, args = ["1"], []
        if like:
            where.append("type GLOB ?")
            args.append(like)
        if started is not None:
            where.append("started > 0" if started else "started = 0")
        rows = await self.db.sql(f"SELECT * FROM events WHERE {' AND '.join(where)} ORDER BY n DESC LIMIT ?", *args, limit)
        return [read(row, written=["data"]) for row in rows]

    async def get(self, id_: str) -> Row | None:
        rows = await self.db.sql("SELECT * FROM events WHERE id = ?", id_)
        return read(rows[0], written=["data"]) if rows else None
