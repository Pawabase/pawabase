"""What every storage_api feature shares, built once per app. Tests build their own with a fake idhub, Redis and store."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from gatekit import EventBus, GateSettings, Kit
from redis.asyncio import Redis
from sillo import HttpContext

from storage_api.buckets.state import States
from storage_api.platform.crypto import SecretBox
from storage_api.platform.secrets import Secrets
from storage_api.platform.settings import InstanceSettings
from storage_api.settings import Settings
from storage_api.store.manager import StorageManager

STATE_KEY = "storage_api"


class StorageApi:
    def __init__(self, settings: Settings, *, kit: Kit | None = None, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.idhub_url, settings.service_key, database_url=settings.database_url), redis=self.redis)
        self.events = EventBus("storage_api", self.redis)
        #: Outbound calls to other services. Tests swap the transport.
        self.http = httpx.AsyncClient(timeout=10, transport=transport)
        self.box = SecretBox(settings.secret)
        self.instance = InstanceSettings(self.kit)
        self.states = States(self.kit, self.redis, self.instance, Secrets(), settings)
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


def storage_api_of(ctx: HttpContext) -> StorageApi:
    return ctx.base_app.state[STATE_KEY]
