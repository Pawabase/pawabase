"""What every part of the service shares."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any

import httpx
from gatekit import GateSettings, Kit, Principal
from gatekit.events import EventBus
from redis.asyncio import Redis
from sillo import HttpContext

from functions.bridge import Call, Calls
from functions.deploy.packages import Packages
from functions.runtime.manager import Runtime
from functions.runtime.protocol import Answer
from functions.settings import Settings
from functions.store import Store
from functions.webhooks.store import Webhooks
from functions.work import Worker

STATE_KEY = "functions"


def person(principal: Principal | None) -> dict[str, Any] | None:
    """Who is calling, as the code sees them."""
    if principal is None:
        return None
    claims = principal.claims
    return {"id": principal.identity, "email": principal.email, "roles": principal.roles, "permissions": principal.permissions, "org": principal.org_id or principal.org,
            "orgRole": claims.get("org_role"), "orgPermissions": principal.org_permissions}  # fmt: skip


class Functions:
    def __init__(self, settings: Settings, *, kit: Kit | None = None, runner: httpx.AsyncBaseTransport | None = None, redis: Redis | None = None,
                 outside: httpx.AsyncBaseTransport | None = None) -> None:  # fmt: skip
        self.settings = settings
        self.redis = redis if redis is not None else (Redis.from_url(settings.redis_url, decode_responses=True) if settings.redis_url else None)
        self.kit = kit or Kit(GateSettings(settings.idhub_url, settings.service_key), redis=self.redis)
        self.store = Store(settings.data, settings.secret, keep_runs=settings.keep_runs, keep_events=settings.keep_events)
        self.webhooks = Webhooks(self.store)
        self.runtime = Runtime(settings, transport=runner)
        self.packages = Packages(settings.data, settings.registry, transport=outside)
        self.http = httpx.AsyncClient(timeout=settings.timeout, transport=outside)
        self.events = EventBus("functions", self.redis)
        self.calls = Calls()
        self.worker = Worker(self)
        self._working: set[asyncio.Task[Any]] = set()

    def address(self, name: str) -> str:
        return f"{(self.settings.project_url or 'http://localhost').rstrip('/')}/functions/v1/{name}"

    async def run(self, function: dict[str, Any], *, method: str, headers: dict[str, str], body: bytes, path: str = "", query: str = "", code: str | None = None,
                  principal: Principal | None = None, trigger: dict[str, Any] | None = None, event: dict[str, Any] | None = None, depth: int = 0, patient: bool = False) -> Answer:  # fmt: skip
        """Run *function* once (or *code* in its place). *patient* waits for a free place as long as it takes."""
        call = Call(function["name"], principal, headers.get("authorization", "") if principal else "", function["admin"], function["sql"], depth)
        env = {"PAWABASE_URL": self.settings.project_url, "PAWABASE_KEY": self.settings.publishable_key, "PAWABASE_PROJECT": self.settings.project_ref,
               **await self.store.values()}  # fmt: skip
        head = {"code": code or function["code"], "env": env, "user": person(principal), "method": method, "path": path or "/", "headers": headers, "event": event,
                "url": f"{self.address(function['name'])}{path}{f'?{query}' if query else ''}", "trigger": trigger or {"kind": "call"},
                "bridge": {"url": f"http://127.0.0.1:{self.settings.port}/bridge", "word": call.word}}  # fmt: skip
        self.calls.running[call.word] = call
        try:
            return await self.runtime.run(head, body, patient=patient)
        finally:
            del self.calls.running[call.word]

    async def publish(self, event: dict[str, Any]) -> None:
        """Send *event* to the instance. It comes back from Redis like any other; without Redis it is taken straight away."""
        await self.events.send(event)
        if self.redis is None:
            await self.worker.handle(event)

    async def enqueue(self, job: dict[str, Any]) -> int:
        made = await self.store.queue(job)
        self.worker.wake.set()
        return made

    def later(self, work: Coroutine[Any, Any, Any]) -> None:
        """Do *work* after the answer went out."""
        task = asyncio.create_task(work)
        self._working.add(task)
        task.add_done_callback(self._working.discard)

    async def start(self) -> None:
        if self.settings.spin and not self.settings.sleep_after and await self.store.any():
            self.runtime.start()  # otherwise the first call starts it
        if self.settings.run_worker:
            await self.worker.start()

    async def close(self) -> None:
        await self.worker.stop()
        await asyncio.gather(*self._working, return_exceptions=True)
        await self.runtime.stop()
        await self.http.aclose()
        await self.kit.close()
        if self.redis is not None:
            await self.redis.aclose()
        self.store.close()


def service_of(ctx: HttpContext) -> Functions:
    return ctx.base_app.state[STATE_KEY]
