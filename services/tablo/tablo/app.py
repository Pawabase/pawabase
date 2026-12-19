"""Tablo, the instance's data service: ``uvicorn tablo.app:app --port 29653``.

``/rest/vN`` is each environment's compiled data API (see ``rest.dispatch``); ``/platform/v1/envs/{env}/…`` manages definitions,
tables and the database; ``/internal/v1`` serves the other services; ``/connect/v1`` is where database connectors call in.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket

from gatekit import consume, wire
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import DatabaseConfig, Record
from tortoise import connections

from tablo.capture.cdc import ChangeCapture
from tablo.connectors import routes as connector_routes
from tablo.connectors import tunnel
from tablo.container import STATE_KEY, Tablo
from tablo.database import internal as sql_internal
from tablo.database import routes as database_routes
from tablo.definitions import lifecycle, public
from tablo.definitions import routes as definition_routes
from tablo.platform import errors
from tablo.rest import types
from tablo.rest.dispatch import DataPlaneDispatcher
from tablo.settings import Settings
from tablo.structure import internal as schema_internal
from tablo.structure import routes as structure_routes

VERSION = "1.0.0"

MODEL_MODULES = (
    "tablo.definitions.models",
    "tablo.structure.models",
    "tablo.database.models",
    "tablo.connectors.models",
)
#: What ``/platform/v1`` carries, in the old server's order.
PLATFORM = (definition_routes.register, database_routes.register, connector_routes.register, structure_routes.register, types.register)
INTERNAL = (sql_internal.register, schema_internal.register)


def create_app(settings: Settings | None = None, *, tablo: Tablo | None = None) -> SilloApp:
    settings = settings or Settings()
    t = tablo or Tablo(settings)
    app = SilloApp(title="Tablo", version=VERSION, description="The data service of a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = t
    # Registered before the gate so it runs inside it: the gate has resolved the key when a /rest request arrives.
    app.use(DataPlaneDispatcher, tablo=t)
    t.db = wire(
        app, service="tablo", kit=t.kit, redis=t.redis,
        record=Record(DatabaseConfig(url=settings.database_url, generate_schemas=settings.generate_schemas), model_modules=MODEL_MODULES),
    )  # fmt: skip
    errors.install(app)

    platform = Router(prefix="/platform/v1", tags=["platform"])
    for add in PLATFORM:
        add(platform, t)
    internal = Router(prefix="/internal/v1", tags=["internal"])
    for add in INTERNAL:
        add(internal, t)
    for router in (internal, platform):
        app.mount_router(router)
    public.register(app)
    tunnel.register(app, t)
    tasks: list[asyncio.Task[None]] = []

    @app.on_startup
    async def start():
        if not settings.run_workers:
            return
        if settings.change_capture:
            t.capture = ChangeCapture(t)
            await t.capture.start()
        if t.redis is not None:
            consumer = f"{socket.gethostname()}-{id(t)}"
            tasks.append(asyncio.create_task(consume(t.redis, lifecycle.GROUP, consumer, lambda event: lifecycle.handle(t, event))))

    @app.on_shutdown
    async def stop():
        for task in tasks:
            task.cancel()
        with contextlib.suppress(BaseException):
            await asyncio.gather(*tasks, return_exceptions=True)
        await t.close()

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
        except Exception:  # noqa: BLE001 - any failure means not ready
            return json({"status": "unavailable", "service": "tablo"}, status_code=503)
        return {"status": "ok", "service": "tablo", "version": VERSION}

    return app


app = create_app()
