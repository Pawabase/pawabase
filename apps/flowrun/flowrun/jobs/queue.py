"""The job queue, in Postgres.

A worker claims one row with ``FOR UPDATE SKIP LOCKED`` and holds it for a visibility timeout; a job whose worker died is claimed again when
that passes. Among the jobs that are due, the oldest goes first.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

from tortoise import connections

from flowrun.platform.ids import new_ulid

#: Seconds a claimed job is held unless the caller says otherwise: longer than any job's own timeout.
VISIBILITY = 960.0

CLAIM = """
UPDATE pb_job_queue SET reserved_until = now() + $2::float8 * interval '1 second', reserved_by = $3, deliveries = deliveries + 1
WHERE id = (
    SELECT q.id FROM pb_job_queue q
    WHERE q.queue = $1 AND q.available_at <= now() AND (q.reserved_until IS NULL OR q.reserved_until <= now())
    ORDER BY q.available_at, q.id LIMIT 1 FOR UPDATE OF q SKIP LOCKED
) RETURNING id, queue, job, params, deliveries
"""
PUSH = """
INSERT INTO pb_job_queue (id, queue, job, params, available_at, deliveries, created_at, updated_at)
VALUES ($1, $2, $3, $4::jsonb, now() + $5::float8 * interval '1 second', 0, now(), now())
"""


@dataclass(slots=True)
class Claimed:
    id: str
    queue: str
    job: str
    params: dict[str, Any]
    deliveries: int


class PostgresQueue:
    def __init__(self) -> None:
        #: Set when this process queued something, so its own worker need not wait for the next poll.
        self.pushed = asyncio.Event()

    async def push(self, queue: str, *, job: str, params: dict[str, Any], delay: float = 0, id: str | None = None, using: Any = None) -> str:
        job_id = id or new_ulid()
        db = using or connections.get("default")
        await db.execute_query(PUSH, [job_id, queue, job, json.dumps(params, default=str), float(delay or 0)])
        if not delay:
            self.pushed.set()
        return job_id

    async def claim(self, queue: str, *, worker: str = "", visibility: float = VISIBILITY) -> Claimed | None:
        rows = await connections.get("default").execute_query_dict(CLAIM, [queue, float(visibility), worker])
        if not rows:
            return None
        row = dict(rows[0])
        if isinstance(row["params"], str):
            row["params"] = json.loads(row["params"])
        return Claimed(**row)

    async def ack(self, job_id: str) -> None:
        await connections.get("default").execute_query("DELETE FROM pb_job_queue WHERE id = $1", [job_id])

    async def size(self, queue: str) -> int:
        """How many jobs wait, delayed ones included."""
        return await self._count("(reserved_until IS NULL OR reserved_until <= now())", queue)

    async def in_flight(self, queue: str) -> int:
        return await self._count("reserved_until > now()", queue)

    @staticmethod
    async def _count(where: str, queue: str) -> int:
        rows = await connections.get("default").execute_query_dict(
            f"SELECT count(*) AS n FROM pb_job_queue WHERE queue = $1 AND {where}", [queue]
        )
        return int(rows[0]["n"])
