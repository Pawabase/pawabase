"""What every binx feature shares, built once per app. Tests build their own with a fake kessi, Redis and store."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from gatekit import EventBus, GateSettings, Kit
from redis.asyncio import Redis
from sillo import HttpContext

from binx.buckets.state import States
from binx.platform.crypto import SecretBox
from binx.platform.registry import Registry
from binx.platform.secrets import Secrets
from binx.settings import Settings
from binx.store.manager import StorageManager

STATE_KEY = "binx"


class Binx:
    def __init__(self, settings: Settings, *, kit: Kit | None = None, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.kessi_url, settings.service_key), redis=self.redis)
        self.events = EventBus("binx", self.redis)
        #: Outbound calls to other services. Tests swap the transport.
        self.http = httpx.AsyncClient(timeout=10, transport=transport)
        self.box = SecretBox(settings.secret)
        self.registry = Registry(self.kit, self.redis, settings.project_ref)
        self.states = States(self.kit, self.redis, self.registry, Secrets())
        self.storage = StorageManager(self)
        #: The database manager, set when the app is built. Work outside a request runs in ``in_db``.
        self.db: Any = None

    async def in_db(self, work: Callable[[], Awaitable[Any]]) -> Any:
        """Run *work* with the database context a background task lacks."""
        return await self.db.ensure_context(None, work)

    async def close(self) -> None:
        await self.storage.close()
        await self.http.aclose()
        await self.kit.close()
        if self.redis is not None:
            await self.redis.aclose()


def binx_of(ctx: HttpContext) -> Binx:
    return ctx.base_app.state[STATE_KEY]
