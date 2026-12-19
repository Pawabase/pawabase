"""What every tendo feature shares, built once per app and handed to them explicitly."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from gatekit import EventBus, GateSettings, Kit
from redis.asyncio import Redis
from sillo import HttpContext
from sillo.storage.base import Driver

from tendo.platform.s3 import S3Driver
from tendo.platform.services import Services
from tendo.settings import Settings

STATE_KEY = "tendo"
logger = logging.getLogger("tendo")


class Tendo:
    def __init__(
        self,
        settings: Settings,
        *,
        kit: Kit | None = None,
        redis: Redis | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        drivers: Callable[[str], Driver] | None = None,
    ) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.kessi_url, settings.service_key), redis=self.redis)
        self.events = EventBus("tendo", self.redis)
        self.http = httpx.AsyncClient(timeout=60, transport=transport)
        self.services = Services(settings, self.http)
        #: Makes the store for a folder of the backup bucket. Tests pass a memory one.
        self._make = drivers
        self._drivers: dict[str, Driver] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        #: A database backup or restore is running: one at a time, since each reads or writes every database.
        self.busy = False
        self.started = time.time()
        #: The database manager, set when the app is built. Work outside a request runs in ``in_db``.
        self.db: Any = None

    @property
    def has_store(self) -> bool:
        s = self.settings
        return self._make is not None or bool(s.s3_endpoint and s.s3_access_key and s.s3_secret_key and s.s3_bucket)

    def store(self, folder: str) -> Driver:
        """The backup store under *folder*, kept open until the app stops."""
        prefix = "/".join(p for p in (self.settings.backup_prefix.strip("/"), folder.strip("/")) if p)
        if prefix not in self._drivers:
            s = self.settings
            self._drivers[prefix] = self._make(prefix) if self._make else S3Driver(
                bucket=s.s3_bucket, endpoint=s.s3_endpoint, region=s.s3_region, access_key=s.s3_access_key,
                secret_key=s.s3_secret_key, prefix=prefix, path_style=s.s3_path_style,
            )  # fmt: skip
        return self._drivers[prefix]

    async def in_db(self, work: Callable[[], Awaitable[Any]]) -> Any:
        """Run *work* with the database context a background task lacks."""
        return await self.db.ensure_context(None, work)

    def spawn(self, work: Callable[[], Awaitable[Any]]) -> asyncio.Task[Any]:
        """Run *work* in the background, kept alive until it ends. A failure is logged; *work* records what its caller must see."""

        async def run() -> None:
            try:
                await self.in_db(work)
            except Exception:
                logger.exception("background work failed")

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def settled(self) -> None:
        """Wait for the background work started so far."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def close(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*list(self._tasks), return_exceptions=True)
        for driver in self._drivers.values():
            await driver.close()
        await self.http.aclose()
        await self.kit.close()
        if self.redis is not None:
            await self.redis.aclose()


def tendo_of(ctx: HttpContext) -> Tendo:
    return ctx.base_app.state[STATE_KEY]
