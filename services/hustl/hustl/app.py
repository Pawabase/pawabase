"""Hustl, the instance's flows and jobs service: ``uvicorn hustl.app:app --port 46093``.

``/flows/v1`` invokes a flow, ``/hooks/v1`` receives inbound webhooks, ``/rest/vN`` serves custom routes, ``/platform/v1`` manages
definitions and inspects runs, ``/internal/v1`` is for the other services.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
from typing import Any

from gatekit import consume, wire
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import DatabaseConfig, Record
from tortoise import connections

from hustl.container import STATE_KEY, Hustl
from hustl.definitions import routes as definition_routes
from hustl.endpoints.dispatch import CustomRouteDispatcher
from hustl.events.envelope import PlatformEvent
from hustl.flows import invoke
from hustl.flows import manage as flow_manage
from hustl.hooks import routes as hook_routes
from hustl.jobs import internal as job_internal
from hustl.jobs import routes as job_routes
from hustl.jobs.environments import PurgeEnvironmentJob
from hustl.jobs.events import ProcessEventJob
from hustl.jobs.worker import start_inline_worker
from hustl.platform import errors
from hustl.schedules.scheduler import PlatformScheduler
from hustl.settings import Settings

VERSION = "1.0.0"

MODEL_MODULES = (
    "hustl.definitions.models",
    "hustl.endpoints.models",
    "hustl.flows.models",
    "hustl.events.models",
    "hustl.hooks.models",
    "hustl.schedules.models",
    "hustl.jobs.models",
)
PLATFORM = (definition_routes.register, flow_manage.register, job_routes.register)
INTERNAL = (job_internal.register,)
GROUP = "hustl"


def create_app(settings: Settings | None = None, *, hustl: Hustl | None = None) -> SilloApp:
    settings = settings or Settings()
    h = hustl or Hustl(settings)
    app = SilloApp(title="Hustl", version=VERSION, description="Flows, jobs, schedules and webhooks of a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = h
    h.app = app
    app.use(CustomRouteDispatcher, hustl=h)
    h.db = wire(
        app, service="hustl", kit=h.kit, redis=h.redis,
        record=Record(DatabaseConfig(url=settings.database_url, generate_schemas=settings.generate_schemas), model_modules=MODEL_MODULES),
    )  # fmt: skip
    errors.install(app)

    platform = Router(prefix="/platform/v1", tags=["platform"])
    for add in PLATFORM:
        add(platform, h)
    internal = Router(prefix="/internal/v1", tags=["internal"])
    for add in INTERNAL:
        add(internal, h)
    for router in (internal, platform):
        app.mount_router(router)
    invoke.register(app, h)
    hook_routes.register(app, h)
    tasks: list[asyncio.Task[None]] = []
    stop = asyncio.Event()

    async def handle_event(event: dict[str, Any]) -> None:
        env = event.get("env") or ""
        kind = event.get("type") or ""
        if kind == "environment.deleted" and env:
            await h.dispatch(PurgeEnvironmentJob, env=env, target=env, source="event")
            return
        if kind in ("environment.created", "environment.updated", "database.restored") and env:
            h.forget(env)
        if not env or env == "*":
            return
        envelope = PlatformEvent.from_dict(event)
        await h.dispatch(ProcessEventJob, env=env, target=envelope.name, source="event", event=event)

    @app.on_startup
    async def start():
        if settings.worker_mode == "inline" or settings.inline_worker:
            app.state["inline_worker"] = start_inline_worker(h)
        if settings.inline_scheduler:
            scheduler = PlatformScheduler(h)
            await scheduler.start()
            app.state["inline_scheduler"] = scheduler
        if settings.worker_mode == "process":
            from hustl.cli import planned_children
            from hustl.jobs.supervisor import Supervisor

            supervisor = Supervisor()
            for name, command in planned_children(settings):
                supervisor.add(name, command)
            if supervisor.children:
                supervisor.start()
                app.state["supervisor"] = supervisor
        if h.redis is not None and settings.worker_mode != "external":
            consumer = f"{socket.gethostname()}-{id(h)}"
            tasks.append(asyncio.create_task(consume(h.redis, GROUP, consumer, handle_event)))

    @app.on_shutdown
    async def halt():
        stop.set()
        inline = app.state.get("inline_worker")
        if inline is not None:
            inline.stop()
            if inline.task is not None:
                with contextlib.suppress(BaseException):
                    await inline.task
        scheduler = app.state.get("inline_scheduler")
        if scheduler is not None:
            await scheduler.stop()
        supervisor = app.state.get("supervisor")
        if supervisor is not None:
            await supervisor.stop()
        for task in tasks:
            task.cancel()
        with contextlib.suppress(BaseException):
            await asyncio.gather(*tasks, return_exceptions=True)
        await h.close()

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
        except Exception:  # noqa: BLE001 - any failure means not ready
            return json({"status": "unavailable", "service": "hustl"}, status_code=503)
        return {"status": "ok", "service": "hustl", "version": VERSION}

    return app


app = create_app()
