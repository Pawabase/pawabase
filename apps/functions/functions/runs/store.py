"""One line for each time a function ran."""

from __future__ import annotations

import json
from typing import Any

from functions.common.clock import now
from functions.runtime.protocol import Answer
from functions.store.database import Database, Row, per_step, read


class Runs:
    def __init__(self, db: Database, *, keep: int) -> None:
        self.db, self.keep = db, keep

    async def record(
        self, function: str, answer: Answer, *, method: str = "POST", path: str = "/", started_by: str = "call", job_id: int | None = None
    ) -> None:
        made = await self.db.sql(
            """
            INSERT INTO runs (function, at, method, path, status, failed, ms, logs, started_by, job_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING id
            """,
            *(function, now(), method, path[:500], answer.status, int(answer.failed), round(answer.ms, 1)),
            *(json.dumps(answer.logs), started_by, job_id),
        )
        if made[0]["id"] % 100 == 0:
            await self.db.sql("DELETE FROM runs WHERE id <= ?", made[0]["id"] - self.keep)

    async def latest(self, function: str, *, failed: bool | None, limit: int) -> list[Row]:
        only = "" if failed is None else f"AND failed = {int(failed)}"
        rows = await self.db.sql(f"SELECT * FROM runs WHERE function = ? {only} ORDER BY id DESC LIMIT ?", function, limit)
        return [read(row, written=["logs"], flags=["failed"]) for row in rows]

    async def of_job(self, job_id: int) -> list[Row]:
        """Every try of one piece of queued work."""
        rows = await self.db.sql("SELECT at, status, failed, logs, ms FROM runs WHERE job_id = ? ORDER BY id", job_id)
        return [read(row, written=["logs"]) for row in rows]

    async def timeline(self, function: str, since: str, step: int) -> dict[str, Any]:
        """Its runs from *since* on, per *step* seconds, and how long they took.

        Half were faster than ``middle``, 95 in 100 faster than ``slow``.
        """
        bars = await self.db.sql(
            f"""
            SELECT {per_step("at")} AS t, count(*) AS total, sum(failed) AS failed
            FROM runs WHERE function = ? AND at >= ? GROUP BY 1 ORDER BY 1
            """,
            *(step, step, function, since),
        )
        count = sum(bar["total"] for bar in bars)

        async def faster_than(part: float) -> float | None:
            rows = await self.db.sql(
                "SELECT ms FROM runs WHERE function = ? AND at >= ? ORDER BY ms LIMIT 1 OFFSET ?", function, since, int(count * part)
            )
            return rows[0]["ms"] if rows else None

        return {"step": step, "data": bars, "middle": await faster_than(0.5), "slow": await faster_than(0.95)}
