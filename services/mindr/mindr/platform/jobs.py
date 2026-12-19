"""Background work: rows in ``pb_mindr_jobs``, claimed with ``FOR UPDATE SKIP LOCKED``, so any number of processes share it and none is lost."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from tortoise import connections

from mindr.platform.ids import utcnow
from mindr.platform.models import Job

if TYPE_CHECKING:
    from mindr.container import Mindr

logger = logging.getLogger("mindr.jobs")

CONCURRENCY = 8
#: How long past its own timeout a job may be held before its worker counts as dead.
GRACE = 60
KEEP = timedelta(days=1)
SWEEP_EVERY = 30.0

_CLAIM = """
UPDATE pb_mindr_jobs SET status = 'active', attempts = attempts + 1, locked_until = now() + interval '1 hour', updated_at = now()
WHERE id = (SELECT id FROM pb_mindr_jobs WHERE status = 'queued' AND run_at <= now() ORDER BY run_at, id FOR UPDATE SKIP LOCKED LIMIT 1)
RETURNING id
"""


@dataclass
class Kind:
    """How one kind of work is done.

    Attributes:
        run: ``run(platform, env, payload)``.
        tries: Attempts in all; the rest follow ``backoff`` seconds apart, doubling.
        lost: ``lost(platform, env, payload)``, when the worker died and no try is left.
    """

    run: Callable[[Any, str, dict[str, Any]], Awaitable[Any]]
    tries: int = 1
    backoff: float = 15
    timeout: float = 600
    lost: Callable[[Any, str, dict[str, Any]], Awaitable[None]] | None = None


class Jobs:
    def __init__(self, platform: Mindr) -> None:
        self.platform = platform
        self.kinds: dict[str, Kind] = {}
        self._wake = asyncio.Event()
        self._working: set[asyncio.Task[None]] = set()

    def register(self, name: str, kind: Kind) -> None:
        self.kinds[name] = kind

    async def add(self, kind: str, env: str, target: str, payload: dict[str, Any]) -> str:
        if kind not in self.kinds:
            raise ValueError(f"no job kind {kind!r}")
        job = await Job.create(env=env, kind=kind, target=target[:200], payload=payload, run_at=utcnow())
        self._wake.set()
        return job.id

    async def loop(self) -> None:
        """Claim and do jobs until cancelled."""
        swept = 0.0
        while True:
            try:
                if time.monotonic() - swept > SWEEP_EVERY:
                    swept = time.monotonic()
                    await self.platform.in_db(self.sweep)
                if len(self._working) < CONCURRENCY and (job_id := await self.platform.in_db(self._claim)):
                    task = asyncio.create_task(self.platform.in_db(lambda job_id=job_id: self._do(job_id)))
                    self._working.add(task)
                    task.add_done_callback(self._working.discard)
                    continue
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), 1)
                except TimeoutError:
                    pass
            except asyncio.CancelledError:
                await self._stop()
                raise
            except Exception as error:  # noqa: BLE001 - the database away: try again
                logger.warning("the job worker could not look for work: %s", error)
                await asyncio.sleep(1)

    async def _stop(self) -> None:
        for task in self._working:
            task.cancel()
        await asyncio.gather(*self._working, return_exceptions=True)

    async def _claim(self) -> str | None:
        _, rows = await connections.get("default").execute_query(_CLAIM)
        return rows[0]["id"] if rows else None

    async def run_one(self, job_id: str) -> None:
        """Do one job now, whether or not a worker claimed it. Tests and an inline dispatch use this."""
        await self._do(job_id)

    async def drain(self) -> None:
        """Run every queued job, oldest first, until none is left."""
        while True:
            job = await Job.filter(status="queued").order_by("run_at", "id").first()
            if job is None:
                return
            await self._do(job.id)

    async def _do(self, job_id: str) -> None:
        job = await Job.get(id=job_id)
        kind = self.kinds.get(job.kind)
        if kind is None:
            job.status, job.error = "failed", f"no job kind {job.kind!r}"
            await job.save()
            return
        job.locked_until = utcnow() + timedelta(seconds=kind.timeout + GRACE)
        await job.save(update_fields=["locked_until"])
        try:
            await asyncio.wait_for(kind.run(self.platform, job.env, dict(job.payload)), kind.timeout)
            job.status, job.error = "done", ""
        except Exception as error:  # noqa: BLE001 - recorded on the job, and tried again if it may be
            job.error = f"{type(error).__name__}: {error}"[:2000]
            if job.attempts < kind.tries:
                job.status, job.run_at = "queued", utcnow() + timedelta(seconds=kind.backoff * 2 ** (job.attempts - 1))
            else:
                job.status = "failed"
                logger.warning("%s %s in %s failed: %s", job.kind, job.target, job.env, job.error)
        job.locked_until = None
        await job.save()

    async def sweep(self) -> None:
        """Jobs whose worker died go back in the queue, or are given up; old ones are forgotten."""
        for job in await Job.filter(status="active", locked_until__lt=utcnow()):
            kind = self.kinds.get(job.kind)
            again = kind is not None and job.attempts < kind.tries
            claimed = await Job.filter(id=job.id, status="active", locked_until=job.locked_until).update(
                status="queued" if again else "failed", locked_until=None, error="the worker stopped"
            )
            if claimed and not again and kind is not None and kind.lost is not None:
                await kind.lost(self.platform, job.env, dict(job.payload))
        await Job.filter(status__in=["done", "failed"], updated_at__lt=utcnow() - KEEP).delete()
