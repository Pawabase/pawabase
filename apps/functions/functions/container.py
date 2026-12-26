"""What every feature of the service shares, built once per app. Tests build their own with a fake idhub, Redis and runner."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

import httpx
from gatekit import GateSettings, Kit, manage
from gatekit.events import EventBus
from redis.asyncio import Redis
from sillo import HttpContext

from functions.calls.running import Calls
from functions.definitions.store import Definitions
from functions.deploy.packages import Packages
from functions.events.dispatch import dispatch
from functions.events.store import Events
from functions.jobs.store import Jobs
from functions.jobs.worker import Worker
from functions.runs.store import Runs
from functions.runtime.manager import Runtime
from functions.settings import Settings
from functions.store.database import Database
from functions.triggers.store import Triggers
from functions.values.store import Values
from functions.webhooks.incoming.store import Incoming
from functions.webhooks.outgoing.store import Outgoing

STATE_KEY = "functions"


class Functions:
    def __init__(
        self,
        settings: Settings,
        *,
        kit: Kit | None = None,
        redis: Redis | None = None,
        runner: httpx.AsyncBaseTransport | None = None,
        outside: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        if redis is None and settings.redis_url:
            redis = Redis.from_url(settings.redis_url, decode_responses=True)
        self.redis = redis
        self.kit = kit or Kit(GateSettings(settings.idhub_url, settings.service_key), redis=redis)
        self.bus = EventBus("functions", redis)

        # what is remembered
        self.db = Database(settings.data, settings.secret)
        self.definitions = Definitions(self.db)
        self.values = Values(self.db)
        self.triggers = Triggers(self.db)
        self.runs = Runs(self.db, keep=settings.keep_runs)
        self.jobs = Jobs(self.db, keep=settings.keep_events)
        self.events = Events(self.db, self.jobs, keep=settings.keep_events)
        self.outgoing = Outgoing(self.db)
        self.incoming = Incoming(self.db, self.jobs)

        # what does the work. Tests answer for the runner, and for everything outside
        self.runtime = Runtime(settings, transport=runner)
        self.packages = Packages(settings.data, settings.registry, transport=outside)
        self.http = httpx.AsyncClient(timeout=settings.timeout, transport=outside)
        self.calls = Calls()
        self.worker = Worker(self)
        self._later: set[asyncio.Task[Any]] = set()

    async def start(self) -> None:
        if self.settings.spin and not self.settings.sleep_after and await self.definitions.any():
            self.runtime.start()  # otherwise the first call starts it
        if self.settings.run_worker:
            await self.worker.start()

    async def close(self) -> None:
        await self.worker.stop()
        await self.settle()
        await self.runtime.stop()
        await self.http.aclose()
        await self.kit.close()
        if self.redis is not None:
            await self.redis.aclose()
        self.db.close()

    async def publish(self, event: dict[str, Any]) -> None:
        """Send *event* to the instance. It comes back from Redis like any other; without Redis it is taken straight away."""
        await self.bus.send(event)
        if self.redis is None:
            await dispatch(self, event)

    async def enqueue(self, job: dict[str, Any]) -> int:
        made = await self.jobs.queue(job)
        self.worker.wake()
        return made

    async def is_full(self) -> bool:
        """Whether so much is waiting that no more is taken."""
        return await self.jobs.waiting() >= self.settings.max_waiting

    def forget(self) -> None:
        """Read everything that is kept in memory again, because the file was replaced."""
        for kept in (self.definitions, self.values, self.triggers, self.outgoing):
            kept.forget()

    def later(self, work: Coroutine[Any, Any, Any]) -> None:
        """Do *work* after the answer went out."""
        task = asyncio.create_task(work)
        self._later.add(task)
        task.add_done_callback(self._later.discard)

    async def settle(self) -> None:
        """Wait for what was left for :meth:`later`."""
        await asyncio.gather(*self._later, return_exceptions=True)


def service_of(ctx: HttpContext) -> Functions:
    return ctx.base_app.state[STATE_KEY]


def managing(ctx: HttpContext) -> Functions:
    """The service, for whoever manages the project: anything but a secret key is refused."""
    manage(ctx)
    return service_of(ctx)
