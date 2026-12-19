"""Tendo, the instance's agent: ``uvicorn tendo.app:app --port 27364``.

``/agent/v1`` is the control plane's door (agent keys and ``x-tendo-token``). ``/platform/v1/envs/{env}/…`` is Studio's management of
definition backups, snapshots and database backups. The pull loop asks the control plane for signed instructions.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket

from gatekit import consume, wire
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import DatabaseConfig, Record
from tortoise import connections

from tendo import VERSION
from tendo.access.gate import AgentKeyHeader, agent_gate
from tendo.agent import routes as agent_routes
from tendo.container import STATE_KEY, Tendo
from tendo.databases import routes as database_routes
from tendo.databases import service as database_backups
from tendo.environments import lifecycle
from tendo.platform.errors import AgentError
from tendo.settings import Settings
from tendo.snapshots import routes as snapshot_routes
from tendo.snapshots import service as snapshots
from tendo.station import routes as station_routes
from tendo.station.runner import Agent

MODEL_MODULES = (
    "tendo.instance.models",
    "tendo.access.models",
    "tendo.databases.models",
    "tendo.snapshots.models",
    "tendo.station.models",
)


def create_app(settings: Settings | None = None, *, tendo: Tendo | None = None) -> SilloApp:
    settings = settings or Settings()
    t = tendo or Tendo(settings)
    app = SilloApp(title="Tendo", version=VERSION, description="The agent of a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = t
    # Inner first: agent_gate needs the database; AgentKeyHeader is outermost so gatekit never sees a pbag_ key.
    app.use(agent_gate)
    t.db = wire(
        app, service="tendo", kit=t.kit, redis=t.redis,
        record=Record(DatabaseConfig(url=settings.database_url, generate_schemas=settings.generate_schemas), model_modules=MODEL_MODULES),
    )  # fmt: skip
    app.use(AgentKeyHeader)

    async def refused(ctx: HttpContext, exc: AgentError):
        return json(exc.body(), status_code=exc.status)

    app.add_exception_handler(AgentError, refused)

    platform = Router(prefix="/platform/v1", tags=["platform"])
    snapshot_routes.register(platform)
    database_routes.register(platform)
    station_routes.register(platform)
    agent = Router(prefix="/agent/v1", tags=["agent"])
    agent_routes.register(agent)
    for router in (agent, platform):
        app.mount_router(router)

    stop = asyncio.Event()
    tasks: list[asyncio.Task[None]] = []

    @app.on_startup
    async def start():
        if not settings.run_workers:
            return
        if t.redis is not None:
            consumer = f"{socket.gethostname()}-{id(t)}"
            tasks.append(asyncio.create_task(consume(t.redis, lifecycle.GROUP, consumer, lambda event: lifecycle.handle(t, event))))
        tasks.append(asyncio.create_task(_schedules(t, stop)))
        if settings.station_url and settings.station_token:
            tasks.append(asyncio.create_task(Agent(t).run(stop)))

    @app.on_shutdown
    async def shutdown():
        stop.set()
        for task in tasks:
            task.cancel()
        with contextlib.suppress(BaseException):
            await asyncio.gather(*tasks, return_exceptions=True)
        await t.close()

    @app.get("/health", summary="Liveness", tags=["service"], exclude_from_schema=True)
    async def health(ctx: HttpContext):
        return {"status": "ok", "service": "tendo", "version": VERSION}

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
        except Exception:  # noqa: BLE001
            return json({"status": "unavailable", "service": "tendo"}, status_code=503)
        return {"status": "ok", "service": "tendo", "version": VERSION}

    return app


async def _schedules(t: Tendo, stop: asyncio.Event) -> None:
    while not stop.is_set():
        try:
            await t.in_db(lambda: snapshots.run_due(t))
            await t.in_db(lambda: database_backups.run_due(t))
        except Exception:  # noqa: BLE001
            pass
        try:
            await asyncio.wait_for(stop.wait(), timeout=60)
        except TimeoutError:
            pass


app = create_app()
