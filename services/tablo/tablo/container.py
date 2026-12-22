"""What every tablo feature shares. One per process, on the app's state; the features reach it with ``tablo_of(ctx)`` or a closure."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from gatekit import EventBus, GateSettings, Kit, note, span
from redis.asyncio import Redis
from sillo import HttpContext
from sillo.cache import MemoryCache, RedisCache
from sillo.cache import base as cache_base

from tablo.definitions.state import DataState, StateCache
from tablo.engine.source import DataSourcePool
from tablo.platform.crypto import SecretBox
from tablo.platform.dburl import pooled
from tablo.platform.settings import InstanceSettings, SettingsCache
from tablo.settings import Settings

STATE_KEY = "tablo"


class Tablo:
    def __init__(self, settings: Settings, *, kit: Kit | None = None, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.idhub_url, settings.service_key, database_url=settings.database_url), redis=self.redis)
        self.box = SecretBox(settings.secret)
        self.events = EventBus("tablo", self.redis)
        self.instance = SettingsCache(self.kit)
        self.sources = DataSourcePool()
        self.states = StateCache(self)
        # Sillo's cache stores bytes and reads them back as bytes: it needs a client that does not decode, unlike the shared one.
        self._cache_client = Redis.from_url(settings.redis_url) if self.redis is not None and settings.redis_url else None
        self.cache = RedisCache(namespace="tablo", client=self._cache_client) if self._cache_client is not None else MemoryCache(namespace="tablo")
        #: The change-capture poller (``capture.cdc.ChangeCapture``), when this process runs one.
        self.capture: Any = None
        #: Calls to the other services. Tests swap the transport.
        self.http = httpx.AsyncClient(timeout=30, transport=transport)
        #: The database manager, set when the app is built. Work outside a request runs in ``in_db``.
        self.db: Any = None

    async def call(self, service: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Call another service of the instance with tablo's own secret key."""
        url = getattr(self.settings, f"{service}_url").rstrip("/") + path
        headers = {"apikey": self.settings.service_key, **kwargs.pop("headers", {})}
        return await self.http.request(method, url, headers=headers, **kwargs)

    async def in_db(self, work: Callable[[], Awaitable[Any]]) -> Any:
        """Run *work* with the database context a background task lacks."""
        return await self.db.ensure_context(None, work)

    async def close(self) -> None:
        if self.capture is not None:
            await self.capture.stop()
        await self.sources.close()
        await self.http.aclose()
        await self.kit.close()
        if self._cache_client is not None:
            await self._cache_client.aclose()
        if self.redis is not None:
            await self.redis.aclose()

    async def settings_of(self) -> InstanceSettings:
        return await self.instance.get()

    async def state(self) -> DataState:
        """Everything defined, as it is now."""
        return await self.states.get()

    async def state_for_version(self, version: str) -> DataState:
        return await self.states.get_version(version)

    def tuned(self, url: str) -> str:
        return pooled(url, maximum=self.settings.data_pool_max, idle_seconds=self.settings.data_idle_seconds)

    # ── cached reads ─────────────────────────────────────────────────────

    @staticmethod
    def _scope(state: DataState) -> str:
        return state.cache_scope or f"live-{state.version}"

    async def cache_get(self, state: DataState, key: str) -> Any:
        with span("cache", f"get {key}") as step:
            value = await self.cache.get(f"{self._scope(state)}:{key}")
            # Sillo's cache answers a miss with a sentinel object, not None.
            if value is getattr(cache_base, "_MISSING", None):
                value = None
            step.set(result="hit" if value is not None else "miss")
        note("cache", "hit" if value is not None else "miss", append=True)
        return value

    async def cache_set(self, state: DataState, key: str, value: Any, *, ttl: int | None = None, tags: list[str] | None = None) -> None:
        with span("cache", f"set {key}", ttl=ttl):
            # Tagged by resource, not by version: every API version reads the same tables, so a write clears them all.
            await self.cache.set(f"{self._scope(state)}:{key}", value, ttl=ttl, tags=list(tags or []))

    async def cache_invalidate(self, state: DataState, tags: list[str]) -> int:
        if not tags:
            return 0
        with span("cache", "invalidate", tags=list(tags)) as step:
            removed = await self.cache.invalidate_tags(*tags)
            step.set(removed=removed)
            return removed


def tablo_of(ctx: HttpContext) -> Tablo:
    return ctx.base_app.state[STATE_KEY]
