"""What every mindr feature shares, and how a domain plugs its features into the app."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import httpx2
from gatekit import EventBus, GateSettings, Kit
from redis.asyncio import Redis
from rows import PostgresData
from sillo import HttpContext, Router, SilloApp

from mindr.gateway.gateway import Gateway
from mindr.platform.crypto.box import Box
from mindr.platform.jobs import Jobs
from mindr.platform.services import Services
from mindr.platform.state import EnvState, Registry
from mindr.settings import Settings

STATE_KEY = "mindr"
AGENT = {"user-agent": "Pawabase/0.1"}


class Mindr:
    """Passed around as ``platform``."""

    def __init__(self, settings: Settings, *, kit: Kit | None = None, redis: Redis | None = None, transport: httpx.AsyncBaseTransport | None = None, data: Any = None) -> None:
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.kessi_url, settings.service_key), redis=self.redis)
        self.box = Box(settings.secret)
        self.events = EventBus("mindr", self.redis)
        #: The other services. Tests swap the transport.
        self.http = httpx.AsyncClient(timeout=30, transport=transport)
        self.data = data if data is not None else (PostgresData(settings.data_url) if settings.data_url else None)
        self.services = Services(self)
        self.registry = Registry(self)
        #: Calls to model providers and apps. ``outbound2`` is for the SDKs built on httpx2.
        self.outbound = httpx.AsyncClient(timeout=30, follow_redirects=False, headers=AGENT)
        self.outbound2 = httpx2.AsyncClient(timeout=120, follow_redirects=False, headers=AGENT)
        self.ai = Gateway(self)
        self.jobs = Jobs(self)
        #: The app and the database manager, set when the app is built. Work outside a request runs in ``in_db``.
        self.app: SilloApp | None = None
        self.db: Any = None

    async def state(self, env: str) -> EnvState:
        """What this piece of work knows of *env*: its policies now, and its tables, flows, secrets and limits when asked for."""
        return EnvState(self, env, await self.kit.engine(env))

    async def dispatch(self, kind: Any, *, env: str, target: str = "", source: str = "", **payload: Any) -> str:
        """Do *kind* of work off the request path. Returns the job's id. In tests (no workers) the job runs before this returns."""
        name = kind if isinstance(kind, str) else getattr(kind, "kind", str(kind))
        job_id = await self.jobs.add(name, env, target, payload)
        if not self.settings.run_workers:
            await self.in_db(lambda: self.jobs.run_one(job_id))
        return job_id

    async def in_db(self, work: Callable[[], Awaitable[Any]]) -> Any:
        """Run *work* with the database context a background task lacks."""
        return await self.db.ensure_context(None, work)

    async def close(self) -> None:
        await self.http.aclose()
        if self.data is not None:
            await self.data.close()
        await self.outbound.aclose()
        await self.outbound2.aclose()
        await self.kit.close()
        if self.redis is not None:
            await self.redis.aclose()


@dataclass
class Domain:
    """One domain's features, registered by its ``__init__``.

    Attributes:
        models: Dotted paths of its model modules.
        platform: ``register(router, platform)`` functions for ``/platform/v1``.
        data: ``register(router, platform)`` functions for ``/ai/v1``, and the same paths without the prefix.
        loops: Background coroutines ``loop(platform)``, started with the app and cancelled with it.
        prepare: ``prepare(platform)`` coroutines, run once the database is up and before the first request.
        setup: ``setup(platform)`` functions, called once when the app is built.
    """

    name: str
    models: list[str] = field(default_factory=list)
    platform: list[Callable[[Router, Mindr], None]] = field(default_factory=list)
    data: list[Callable[[Router, Mindr], None]] = field(default_factory=list)
    loops: list[Callable[[Mindr], Awaitable[None]]] = field(default_factory=list)
    prepare: list[Callable[[Mindr], Awaitable[None]]] = field(default_factory=list)
    setup: list[Callable[[Mindr], None]] = field(default_factory=list)


def mindr_of(ctx: HttpContext) -> Mindr:
    return ctx.base_app.state[STATE_KEY]
