"""What every control feature shares, and how a domain plugs its features into the app."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from gatekit import EventBus, GateSettings, Kit
from redis.asyncio import Redis
from gatekit.data import data_for
from gatekit.database import POSTGRES, SQLITE
from gatekit.sqlite import is_sqlite
from sillo import HttpContext, Router, SilloApp

from control import manage
from control.platform.crypto.box import Keys
from control.settings import Settings

STATE_KEY = "control"


class Control:
    def __init__(self, settings: Settings, *, kit: Kit | None = None, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.idhub_url, settings.service_key, database_url=settings.database_url), redis=self.redis)
        self.keys = Keys(settings.secret)
        self.events = EventBus("control", self.redis)
        #: Outbound calls, to the other services and to the world. Tests swap the transport.
        self.http = httpx.AsyncClient(timeout=15, transport=transport)
        self.data = data_for(settings.data_url) if settings.data_url else None
        #: The database manager, set when the app is built. Work outside a request runs in ``in_db``.
        self.db: Any = None

    async def call(self, service: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
        """Call another service of the instance with control's own secret key. ``/platform/v1/<area>`` is a management area: the owner's own prefix is put in front of it."""
        path = manage.real_path(service, path)
        if not self.has(service):
            raise httpx.ConnectError(f"{service} is turned off in this project")
        url = getattr(self.settings, f"{service}_url").rstrip("/") + path
        headers = {"apikey": self.settings.service_key, **kwargs.pop("headers", {})}
        return await self.http.request(method, url, headers=headers, **kwargs)

    def has(self, service: str) -> bool:
        """Whether this project runs *service*. One left out (``PAWABASE_OFF``, or no address for it) is not one that is down."""
        return bool(getattr(self.settings, f"{service}_url")) and service not in {part.strip() for part in self.settings.off.split(",")}

    @property
    def engine(self) -> str:
        """What the project's data is on: ``postgres`` or ``sqlite``."""
        return SQLITE if is_sqlite(self.settings.data_url or self.settings.database_url) else POSTGRES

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
        mounts: ``mount(app)`` functions for routers with a prefix of their own (``/env/v1``, ``/ops/v1``). Never ``/platform/v1``.
        loops: Background coroutines ``loop(control)``, started with the app when ``run_workers`` is on and cancelled with it.
        setup: ``setup(control)`` functions, called once when the app is built.
    """

    name: str
    models: list[str] = field(default_factory=list)
    #: The prefix its ``platform`` routes are served under.
    manage: str = ""
    platform: list[Callable[[Router], None]] = field(default_factory=list)
    mounts: list[Callable[[SilloApp], None]] = field(default_factory=list)
    loops: list[Callable[[Control], Awaitable[None]]] = field(default_factory=list)
    setup: list[Callable[[Control], None]] = field(default_factory=list)


def control_of(ctx: HttpContext) -> Control:
    return ctx.base_app.state[STATE_KEY]
