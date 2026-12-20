"""The worker and the scheduler as processes of their own: ``python -m flowrun worker`` and ``python -m flowrun scheduler``.

Both build the same application the server does, headlessly, so they share its database, queue, events and code. A signal asks them to
finish: the worker completes the jobs it has started, the scheduler stops firing.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import socket
from typing import Any

from flowrun.app import create_app
from flowrun.container import STATE_KEY
from flowrun.jobs.worker import build_worker, heartbeat, worker_queues
from flowrun.schedules.scheduler import PlatformScheduler
from flowrun.settings import Settings

logger = logging.getLogger("flowrun.runner")


def _stop_on_signals(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        with contextlib.suppress(NotImplementedError):
            loop.add_signal_handler(sig, stop.set)


async def _leave_with_parent(stop: asyncio.Event, interval: float = 2.0) -> None:
    """End when the process that started this one is gone."""
    parent = os.getppid()
    while not stop.is_set():
        await asyncio.sleep(interval)
        if os.getppid() != parent:
            logger.warning("the parent process is gone; stopping")
            stop.set()


async def work(platform: Any, settings: Settings, stop: asyncio.Event) -> None:
    """Consume the platform's queues until *stop* is set. Returns once the jobs in progress have finished."""
    queues = worker_queues()
    worker = build_worker(platform, queues=queues, concurrency=settings.worker_concurrency)
    name = f"worker:{socket.gethostname()}:{os.getpid()}"
    beat = asyncio.create_task(heartbeat(name, queues, worker, stop), name="worker-heartbeat")
    running = asyncio.create_task(worker.run(), name="worker")
    logger.info("worker %s running on %s", name, ", ".join(queues))
    await stop.wait()
    worker.stop()
    with contextlib.suppress(BaseException):
        await asyncio.wait_for(running, timeout=settings.drain_grace + 30)
    await beat


async def schedule(platform: Any, stop: asyncio.Event) -> None:
    """Fire schedules and platform housekeeping until *stop* is set."""
    scheduler = PlatformScheduler(platform)
    await scheduler.start()
    logger.info("scheduler running")
    try:
        await stop.wait()
    finally:
        await scheduler.stop()


async def run(role: str, settings: Settings | None = None) -> None:
    """Run the ``worker`` or ``scheduler`` role until a signal arrives."""
    settings = settings or Settings()
    settings.worker_mode = "external"
    app = create_app(settings)
    await app._startup()
    stop = asyncio.Event()
    _stop_on_signals(stop)
    watcher = asyncio.create_task(_leave_with_parent(stop), name="parent-watch")
    platform = app.state[STATE_KEY]
    try:
        if role == "worker":
            await work(platform, settings, stop)
        else:
            await schedule(platform, stop)
    finally:
        watcher.cancel()
        await app._shutdown()

