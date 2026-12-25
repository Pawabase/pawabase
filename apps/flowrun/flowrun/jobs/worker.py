"""The queue worker: a task of the server process.

Claims jobs from Postgres with ``SKIP LOCKED``, runs them, and reports a heartbeat Studio shows under Workers.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import socket
import zlib
from datetime import UTC, datetime
from typing import Any

from flowrun.container import PLATFORM_QUEUES
from flowrun.jobs.base import WORKER_NAME
from flowrun.platform.fields import upsert

logger = logging.getLogger("flowrun.worker")


def worker_queues() -> list[str]:
    """The queues a worker serves, in the order it looks at them.

    A worker takes work from the first queue that has any, so one order for every worker means a long queue near the front starves the
    ones behind it (a backlog of webhook deliveries kept flows waiting for good). The three busy queues are therefore rotated by worker
    process: every worker serves all of them, and each one is first for some worker.
    """
    extra = [q.strip() for q in os.getenv("FLOWRUN_WORKER_QUEUES", "").split(",") if q.strip()]
    queues = PLATFORM_QUEUES + [q for q in extra if q not in PLATFORM_QUEUES]
    busy = [q for q in ("events", "webhooks", "flows") if q in queues]
    if len(busy) > 1:
        turn = zlib.crc32(f"{socket.gethostname()}:{os.getpid()}".encode()) % len(busy)
        rotated = iter(busy[turn:] + busy[:turn])
        queues = [next(rotated) if q in busy else q for q in queues]
    return queues


class QueueWorker:
    """Claims due jobs and runs them until stopped."""

    def __init__(self, platform: Any, *, queues: list[str] | None = None, concurrency: int = 4, sleep: float = 1.0) -> None:
        self.platform = platform
        self.queues = queues or worker_queues()
        self.concurrency = concurrency
        self.sleep = sleep
        self._jobs_processed = 0
        self._paused = False
        self._stop = asyncio.Event()
        self.options = self

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        running: set[asyncio.Task[None]] = set()
        idle = False
        while not self._stop.is_set():
            running = {task for task in running if not task.done()}
            claimed_any = False
            if idle and not await self.platform.queue.due(self.queues):  # one read, instead of trying to claim from each queue in turn
                await self._rest()
                continue
            while len(running) < self.concurrency and not self._stop.is_set():
                claimed = None
                for name in self.queues:
                    claimed = await self.platform.queue.claim(name, worker=WORKER_NAME)
                    if claimed is not None:
                        break
                if claimed is None:
                    break
                claimed_any = True
                running.add(asyncio.create_task(self._run_one(claimed)))
            if running:
                await asyncio.wait(running, timeout=self.sleep, return_when=asyncio.FIRST_COMPLETED)
            elif not claimed_any:
                await self._rest()
            idle = not running and not claimed_any
        if running:
            await asyncio.gather(*running, return_exceptions=True)

    async def _rest(self) -> None:
        """Until this process queues something, or the next look."""
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self.platform.queue.pushed.wait(), timeout=self.sleep)
        self.platform.queue.pushed.clear()

    async def _run_one(self, claimed: Any) -> None:
        from flowrun.jobs.registry import JOBS

        job_class = JOBS.get(claimed.job)
        try:
            if job_class is None:
                logger.error("unknown job %s", claimed.job)
            else:
                job = job_class(platform=self.platform, job_id=claimed.id, **claimed.params)
                await job.fire()
            await self.platform.queue.ack(claimed.id)
            self._jobs_processed += 1
        except Exception:
            logger.exception("job %s failed outside its own handling", claimed.id)


def build_worker(platform: Any, *, queues: list[str] | None = None, concurrency: int = 4, sleep: float = 1.0) -> QueueWorker:
    import flowrun.jobs.registry  # noqa: F401  (every job class must be importable by name)

    return QueueWorker(platform, queues=queues or worker_queues(), concurrency=concurrency, sleep=sleep)


class InlineWorker:
    """A worker running inside the API process (single-process setups)."""

    def __init__(self, platform: Any) -> None:
        self.worker = build_worker(platform, concurrency=2, sleep=0.2)
        self.task: asyncio.Task | None = None

    def start(self) -> InlineWorker:
        self.task = asyncio.create_task(self.worker.run(), name="flowrun-inline-worker")
        return self

    def stop(self) -> None:
        self.worker.stop()


def start_inline_worker(platform: Any) -> InlineWorker:
    return InlineWorker(platform).start()


async def heartbeat(name: str, queues: list[str], worker: QueueWorker, stop: asyncio.Event) -> None:
    from flowrun.jobs.models import WorkerHeartbeat

    started = datetime.now(UTC)
    while not stop.is_set():
        await upsert(
            WorkerHeartbeat,
            name=name,
            defaults={
                "kind": "worker",
                "queues": queues,
                "started_at": started,
                "last_seen": datetime.now(UTC),
                "processed": worker._jobs_processed,
                "concurrency": worker.concurrency,
                "status": "paused" if worker._paused else "running",
            },
        )
        try:
            await asyncio.wait_for(stop.wait(), timeout=10)
        except TimeoutError:
            pass
    await WorkerHeartbeat.filter(name=name).update(status="stopped", last_seen=datetime.now(UTC))
