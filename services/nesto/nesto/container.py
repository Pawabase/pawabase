"""What every nesto feature shares, and how a domain plugs its features into the app."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from gatekit import EventBus, GateSettings, Kit
from redis.asyncio import Redis
from rows import PostgresData
from sillo import HttpContext, Router, SilloApp

from nesto import manage
from nesto.platform.crypto.box import Keys
from nesto.settings import Settings

STATE_KEY = "nesto"


class Nesto:
    def __init__(self, settings: Settings, *, kit: Kit | None = None, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.kessi_url, settings.service_key), redis=self.redis)
        self.keys = Keys(settings.secret)
        self.events = EventBus("nesto", self.redis)
        #: Outbound calls, to the other services and to the world. Tests swap the transport.
        self.http = httpx.AsyncClient(timeout=15, transport=transport)
        self.data = PostgresData(settings.data_url) if settings.data_url else None
        #: The database manager, set when the app is built. Work outside a request runs in ``in_db``.
        self.db: Any = None

    async def call(self, service: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Call another service of the instance with nesto's own secret key. ``/platform/v1/<area>`` is a management area: the owner's own prefix is put in front of it."""
        path = manage.real_path(service, path)
        url = getattr(self.settings, f"{service}_url").rstrip("/") + path
        headers = {"apikey": self.settings.service_key, **kwargs.pop("headers", {})}
        return await self.http.request(method, url, headers=headers, **kwargs)

    async def in_db(self, work: Callable[[], Awaitable[Any]]) -> Any:
        """Run *work* with the database context a background task lacks."""
        return await self.db.ensure_context(None, work)

    async def close(self) -> None:
        await self.http.aclose()
        if self.data is not None:
            await self.data.close()
        await self.kit.close()
        if self.redis is not None:
            await self.redis.aclose()


@dataclass
class Domain:
    """One domain's features, registered by its ``__init__``.

    Attributes:
        models: Dotted paths of its model modules.
        platform: ``register(router)`` functions for ``/platform/v1``.
        mounts: ``mount(app)`` functions for routers with a prefix of their own (``/mail/v1``, ``/mcp/v1``). Never ``/platform/v1``.
        loops: Background coroutines ``loop(nesto)``, started with the app when ``run_workers`` is on and cancelled with it.
        setup: ``setup(nesto)`` functions, called once when the app is built.
    """

    name: str
    models: list[str] = field(default_factory=list)
    #: The prefix its ``platform`` routes are served under.
    manage: str = ""
    platform: list[Callable[[Router], None]] = field(default_factory=list)
    mounts: list[Callable[[SilloApp], None]] = field(default_factory=list)
    loops: list[Callable[[Nesto], Awaitable[None]]] = field(default_factory=list)
    setup: list[Callable[[Nesto], None]] = field(default_factory=list)


def nesto_of(ctx: HttpContext) -> Nesto:
    return ctx.base_app.state[STATE_KEY]
