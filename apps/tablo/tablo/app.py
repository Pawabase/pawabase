"""Tablo, the instance's data service: ``uvicorn tablo.app:app --port 29653``.

``/rest/vN`` is the compiled data API (see ``rest.dispatch``); ``/rest/v1/manage/…`` manages definitions,
tables and the database; ``/internal/v1`` serves the other services.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket

from gatekit import consume, wire
from gatekit.database import database
from gatekit.leader import boot, elected
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import Record
from tortoise import connections

from tablo.capture.cdc import ChangeCapture
from tablo.container import STATE_KEY, Tablo
from tablo.database import engine as database_engine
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
from tablo.structure.watch import watch_for

VERSION = "1.0.0"

MODEL_MODULES = (
    "tablo.definitions.models",
    "tablo.structure.models",
    "tablo.database.models",
)
#: What ``/platform/v1`` carries, in the old server's order.
PLATFORM = (definition_routes.register, database_engine.register, database_routes.register, structure_routes.register, types.register)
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
        record=Record(database(settings.database_url, generate_schemas=settings.generate_schemas, schema="meta"), model_modules=MODEL_MODULES),
    )  # fmt: skip
    errors.install(app)

    manage = Router(prefix="/rest/v1/manage", tags=["manage"])
    for add in PLATFORM:
        add(manage, t)
    internal = Router(prefix="/internal/v1", tags=["internal"])
    for add in INTERNAL:
        add(internal, t)
    for router in (internal, manage):
        app.mount_router(router)
    public.register(app)
    tasks: list[asyncio.Task[None]] = []

    watch = watch_for(settings.listen_url or settings.database_url)

    @app.on_startup
    async def start():
        if settings.run_workers:
            watch.start()  # every process: each keeps its own reading of the tables
        if not settings.run_workers or not elected("tablo"):
            return
        if settings.change_capture:
            t.capture = ChangeCapture(t)
            await t.capture.start()
        if t.redis is not None:
            consumer = f"{socket.gethostname()}-{os.getpid()}"
            tasks.append(asyncio.create_task(consume(t.redis, lifecycle.GROUP, consumer, lambda event: lifecycle.handle(t, event))))

    @app.on_shutdown
    async def stop():
        await watch.stop()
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


_boot = boot("tablo")
app = create_app()
_boot.until_started(app)
