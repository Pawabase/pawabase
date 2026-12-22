"""Everything realtime's features share, built once per app."""

from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from gatekit import EventBus, GateSettings, Kit, consume
from redis.asyncio import Redis
from gatekit.data import PostgresData

from realtime.hub import Realtime
from realtime.platform.cluster import Cluster
from realtime.platform.instance import Instance
from realtime.platform.tablo import Tablo
from realtime.records.changes import GROUP, Changes
from realtime.settings import Settings
from realtime.usage.meter import UsageMeter

logger = logging.getLogger("realtime")

STATE_KEY = "realtime"


class RealtimeService:
    def __init__(self, settings: Settings, *, kit: Kit | None = None, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None, data: Any = None) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True, max_connections=settings.redis_max_connections) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.idhub_url, settings.service_key, database_url=settings.database_url), redis=self.redis)
        self.events = EventBus("realtime", self.redis)
        self.tablo = Tablo(data if data is not None else PostgresData(settings.data_url) if settings.data_url else None)
        self.usage = UsageMeter(self.in_db)
        self.instance = Instance(
            settings, kit=self.kit, tablo=self.tablo, events=self.events, usage=self.usage, in_db=self.in_db
        )
        self.realtime = Realtime(settings, platform=self.instance, cluster=Cluster(self.redis))
        self.changes = Changes(self.realtime, self.redis, self.in_db)
        #: The database manager, set when the app is built. Work outside a request runs in :meth:`in_db`.
        self.db: Any = None
        self._tasks: list[asyncio.Task[None]] = []

    async def in_db(self, work: Callable[[], Awaitable[Any]]) -> Any:
        """Run *work* with the database context a socket or a background task lacks."""

        async def run() -> Any:
            return await work()

        return await self.db.ensure_context(None, run)

    async def start(self) -> None:
        await self.realtime.start()
        self._tasks.append(asyncio.create_task(housekeeping(self.realtime, self.settings.sweep_interval), name="realtime-housekeeping"))
        if self.settings.run_workers and self.redis is not None:
            reader = consume(self.redis, GROUP, f"{os.getpid()}-{self.realtime.instance}", self.changes.handle)
            self._tasks.append(asyncio.create_task(reader, name="realtime-changes"))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self.realtime.stop()
        await self.usage.stop()
        await self.tablo.close()
        await self.kit.close()
        if self.redis is not None:
            await self.redis.aclose()


async def housekeeping(realtime: RealtimeService, interval: float) -> None:
    """Run :meth:`Realtime.sweep` every *interval* seconds until cancelled."""
    while True:
        await asyncio.sleep(interval)
        try:
            await realtime.sweep()
        except Exception:
            logger.exception("realtime housekeeping pass failed")
