"""Flowrun, the instance's flows and jobs service: ``uvicorn flowrun.app:app --port 46093``.

``/flows/v1`` invokes a flow, ``/hooks/v1`` receives inbound webhooks, ``/rest/vN`` serves custom routes, ``/platform/v1`` manages
definitions and inspects runs, ``/internal/v1`` is for the other services.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
from typing import Any

from gatekit import consume, wire
from gatekit.database import database
from gatekit.leader import boot, elected
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import Record
from tortoise import connections

from flowrun.container import ROUTED, STATE_KEY, Flowrun
from flowrun.definitions import routes as definition_routes
from flowrun.endpoints.dispatch import CustomRouteDispatcher
from flowrun.flows import invoke
from flowrun.flows import manage as flow_manage
from flowrun.hooks import routes as hook_routes
from flowrun.jobs import internal as job_internal
from flowrun.jobs import routes as job_routes
from flowrun.jobs.worker import start_inline_worker
from flowrun.platform import errors, indexes
from flowrun.schedules.scheduler import PlatformScheduler
from flowrun.settings import Settings

VERSION = "1.0.0"

MODEL_MODULES = (
    "flowrun.definitions.models",
    "flowrun.endpoints.models",
    "flowrun.flows.models",
    "flowrun.events.models",
    "flowrun.hooks.models",
    "flowrun.schedules.models",
    "flowrun.jobs.models",
)
PLATFORM = (definition_routes.register, flow_manage.register, job_routes.register)
INTERNAL = (job_internal.register,)
GROUP = "flowrun"


def create_app(settings: Settings | None = None, *, flowrun: Flowrun | None = None) -> SilloApp:
    settings = settings or Settings()
    h = flowrun or Flowrun(settings)
    app = SilloApp(title="Flowrun", version=VERSION, description="Flows, jobs, schedules and webhooks of a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = h
    h.app = app
    app.use(CustomRouteDispatcher, flowrun=h)
    h.db = wire(
        app, service="flowrun", kit=h.kit, redis=h.redis,
        record=Record(database(settings.database_url, generate_schemas=settings.generate_schemas, schema="flows"), model_modules=MODEL_MODULES),
    )  # fmt: skip
    errors.install(app)

    platform = Router(prefix="/flows/v1/manage", tags=["manage"])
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
        if (event.get("type") or "") == "database.restored":
            h.forget()
        if not event.get(ROUTED):
            await h.intake(event)

    @app.on_startup
    async def start():
        await indexes.ensure()
        if settings.worker_mode == "inline" or settings.inline_worker:
            app.state["inline_worker"] = start_inline_worker(h)
        leader = elected("flowrun")
        if settings.inline_scheduler and leader:
            scheduler = PlatformScheduler(h)
            await scheduler.start()
            app.state["inline_scheduler"] = scheduler
        if settings.worker_mode == "process" and leader:
            from flowrun.cli import planned_children
            from flowrun.jobs.supervisor import Supervisor

            supervisor = Supervisor()
            for name, command in planned_children(settings):
                supervisor.add(name, command)
            if supervisor.children:
                supervisor.start()
                app.state["supervisor"] = supervisor
        if h.redis is not None and settings.worker_mode != "external":
            consumer = f"{socket.gethostname()}-{os.getpid()}"
            tasks.append(asyncio.create_task(consume(h.redis, GROUP, consumer, handle_event, parallel=settings.event_parallel)))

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
            return json({"status": "unavailable", "service": "flowrun"}, status_code=503)
        return {"status": "ok", "service": "flowrun", "version": VERSION}

    return app


_boot = boot("flowrun")
app = create_app()
_boot.until_started(app)
