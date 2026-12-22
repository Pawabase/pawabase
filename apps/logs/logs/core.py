"""What the routes and the background work share, and who does the background work."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Coroutine
from typing import Any

import asyncpg
from sillo import HttpContext

from logs.auth import Auth
from logs.collect import engine, pgbouncer, postgres, tail
from logs.collect.live import Hub
from logs.settings import Settings
from logs.store import retention, schema
from logs.watch import alerts, detect, outbox

logger = logging.getLogger("logs")
STATE = "logs"
LEADER = 8701  # one copy of the background work at a time


class Core:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.auth = Auth(settings)
        self.hub = Hub()
        self.pool: asyncpg.Pool = None  # type: ignore[assignment]  # made in start(), before any request
        self.task: asyncio.Task | None = None
        self.leading = False

    async def start(self) -> None:
        self.pool = await asyncpg.create_pool(self.settings.database_url, min_size=1, max_size=8, command_timeout=60)
        await schema.migrate(self.pool)
        self.task = asyncio.create_task(self.lead())

    def work(self) -> list[Coroutine[Any, Any, None]]:
        s = self.settings
        return [tail.run(self.pool, self.hub, s), postgres.run(self.pool, self.hub, s), pgbouncer.run(self.pool, self.hub, s), engine.run(self.pool), alerts.run(self.pool, s.alert_interval), detect.run(self.pool, s.detect_interval), outbox.run(self.pool, s.private_webhooks), retention.run(self.pool, s)]

    async def lead(self) -> None:
        """Do the background work while holding a database lock, so during a deploy the old and the new copy never both send an alert.
        Losing the lock's connection stops the work; it is taken up again by whoever gets the lock next."""
        while True:
            try:
                conn = await asyncpg.connect(self.settings.leader_url or self.settings.database_url)
                try:
                    while not await conn.fetchval("SELECT pg_try_advisory_lock($1)", LEADER):
                        await asyncio.sleep(1)
                    self.leading = True
                    async with asyncio.TaskGroup() as group:
                        tasks = [group.create_task(w) for w in self.work()]
                        while True:
                            await asyncio.sleep(5)
                            try:
                                await conn.fetchval("SELECT 1", timeout=10)
                            except Exception:
                                for task in tasks:
                                    task.cancel()
                                raise
                finally:
                    self.leading = False
                    conn.terminate()
            except Exception:  # noqa: BLE001
                logger.exception("background work stopped; starting again")
                await asyncio.sleep(2)

    async def close(self) -> None:
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
        if self.pool:
            await self.pool.close()


def core_of(ctx: HttpContext) -> Core:
    return ctx.base_app.state[STATE]  # ctx.app is the mounted router
