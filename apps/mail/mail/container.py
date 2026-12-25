"""What every part of the service shares: its settings, the other services' addresses, and the one that sends."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from gatekit import EventBus, GateSettings, Kit
from redis.asyncio import Redis
from sillo import HttpContext

from mail.settings import Settings

STATE_KEY = "mail"


class Mail:
    def __init__(self, settings: Settings, *, kit: Kit | None = None, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.idhub_url, settings.service_key, database_url=settings.database_url), redis=self.redis)
        self.events = EventBus("mail", self.redis)
        #: Calls to the other services. Tests swap the transport.
        self.http = httpx.AsyncClient(timeout=15, transport=transport)
        #: Sends the messages; set when the app is built (:class:`mail.manager.MailManager`).
        self.manager: Any = None
        #: The database manager, set when the app is built. Work outside a request runs in ``in_db``.
        self.db: Any = None

    async def call(self, service: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Call another service of the instance with this service's own secret key."""
        url = getattr(self.settings, f"{service}_url").rstrip("/") + path
        return await self.http.request(method, url, headers={"apikey": self.settings.service_key}, **kwargs)

    async def in_db(self, work: Callable[[], Awaitable[Any]]) -> Any:
        """Run *work* with the database context a background task lacks."""
        return await self.db.ensure_context(None, work)

    async def close(self) -> None:
        await self.http.aclose()
        await self.kit.close()
        if self.redis is not None:
            await self.redis.aclose()


def service_of(ctx: HttpContext) -> Mail:
    return ctx.base_app.state[STATE_KEY]
