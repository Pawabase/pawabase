"""The job queue, in the service's own database.

A worker claims one row with ``FOR UPDATE SKIP LOCKED`` (on SQLite, one writer at a time does the same) and holds it for a visibility timeout; a job whose worker died is claimed again when
that passes. Among the jobs that are due, the oldest goes first.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from tortoise import connections

from flowrun.platform.ids import new_ulid

#: Seconds a claimed job is held unless the caller says otherwise: longer than any job's own timeout.
VISIBILITY = 960.0

CLAIM = """
UPDATE pb_job_queue SET reserved_until = $2, reserved_by = $3, deliveries = deliveries + 1
WHERE id = (
    SELECT q.id FROM pb_job_queue q
    WHERE q.queue = $1 AND q.available_at <= $4 AND (q.reserved_until IS NULL OR q.reserved_until <= $4)
    ORDER BY q.available_at, q.id LIMIT 1 FOR UPDATE OF q SKIP LOCKED
) RETURNING id, queue, job, params, deliveries
"""
PUSH = """
INSERT INTO pb_job_queue (id, queue, job, params, available_at, deliveries, created_at, updated_at)
VALUES ($1, $2, $3, $4::jsonb, $5, 0, $6, $6)
"""


@dataclass(slots=True)
class Claimed:
    id: str
    queue: str
    job: str
    params: dict[str, Any]
    deliveries: int


class JobQueue:
    def __init__(self) -> None:
        #: Set when this process queued something, so its own worker need not wait for the next poll.
        self.pushed = asyncio.Event()

    async def push(self, queue: str, *, job: str, params: dict[str, Any], delay: float = 0, id: str | None = None, using: Any = None) -> str:
        job_id = id or new_ulid()
        db, now = using or connections.get("default"), datetime.now(UTC)
        await db.execute_query(PUSH, [job_id, queue, job, json.dumps(params, default=str), now + timedelta(seconds=float(delay or 0)), now])
        if not delay:
            self.pushed.set()
        return job_id

    async def claim(self, queue: str, *, worker: str = "", visibility: float = VISIBILITY) -> Claimed | None:
        now = datetime.now(UTC)
        rows = await connections.get("default").execute_query_dict(CLAIM, [queue, now + timedelta(seconds=visibility), worker, now])
        if not rows:
            return None
        row = dict(rows[0])
        if isinstance(row["params"], str):
            row["params"] = json.loads(row["params"])
        return Claimed(**row)

    async def due(self, queues: list[str]) -> bool:
        """Whether any of *queues* has a job to claim. One cheap read, for a worker with nothing to do."""
        names = ", ".join(f"${n}" for n in range(2, len(queues) + 2))
        where = f"queue IN ({names}) AND available_at <= $1 AND (reserved_until IS NULL OR reserved_until <= $1)"
        return bool(await connections.get("default").execute_query_dict(f"SELECT 1 AS due FROM pb_job_queue WHERE {where} LIMIT 1", [datetime.now(UTC), *queues]))

    async def ack(self, job_id: str) -> None:
        await connections.get("default").execute_query("DELETE FROM pb_job_queue WHERE id = $1", [job_id])

    async def size(self, queue: str) -> int:
        """How many jobs wait, delayed ones included."""
        return await self._count("(reserved_until IS NULL OR reserved_until <= $2)", queue)

    async def in_flight(self, queue: str) -> int:
        return await self._count("reserved_until > $2", queue)

    @staticmethod
    async def _count(where: str, queue: str) -> int:
        rows = await connections.get("default").execute_query_dict(
            f"SELECT count(*) AS n FROM pb_job_queue WHERE queue = $1 AND {where}", [queue, datetime.now(UTC)]
        )
        return int(rows[0]["n"])
