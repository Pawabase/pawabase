"""Binx, the instance's storage API: ``uvicorn binx.app:app --port 35219``. It keeps no file on the instance.

``/storage/v1`` is for applications (and other services), ``/platform/v1/envs/{env}/buckets`` is for managing buckets and their objects.
"""

from __future__ import annotations

import asyncio
import logging

from gatekit import require_service, wire
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import DatabaseConfig, Record
from tortoise import connections

from binx.buckets import routes as buckets
from binx.container import STATE_KEY, Binx
from binx.delivery import routes as delivery
from binx.lifecycle.environments import follow_events
from binx.links import admin_routes as links_admin
from binx.links import routes as links
from binx.objects import admin_routes as objects_admin
from binx.objects import routes as objects
from binx.settings import Settings
from binx.usage import quotas

VERSION = "1.0.0"
MODEL_MODULES = ("binx.buckets.models", "binx.links.models", "binx.usage.models")
logger = logging.getLogger("binx")


def create_app(settings: Settings | None = None, *, binx: Binx | None = None) -> SilloApp:
    settings = settings or Settings()
    b = binx or Binx(settings)
    app = SilloApp(title="Binx", version=VERSION, description="Files with rules, for a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = b
    database = DatabaseConfig(url=settings.database_url, generate_schemas=settings.generate_schemas)
    b.db = wire(app, service="binx", kit=b.kit, redis=b.redis, record=Record(database, model_modules=MODEL_MODULES))

    storage = Router(prefix="/storage/v1", tags=["storage"])
    for feature in (buckets, delivery, objects, links):  # delivery first: /object/public/… before /object/{bucket}/…
        feature.register(storage)
    platform = Router(prefix="/platform/v1")
    for feature in (buckets, objects_admin, links_admin):
        feature.register_platform(platform)
    app.mount_router(storage)
    app.mount_router(platform)

    @app.get("/internal/v1/storage/usage", summary="Bytes this environment holds in the object store", tags=["internal"])
    async def storage_usage(ctx: HttpContext):
        env = require_service(ctx).env
        state = await b.states.load(env)
        total = 0
        for bucket in state.buckets:
            total += await quotas.bucket_bytes(b.storage.driver(state, bucket))
        return {"driver": settings.default_storage().get("driver"), "bytes": total, "truncated": False}

    tasks: list[asyncio.Task[None]] = []

    async def prepare() -> None:
        logger.info(await b.storage.prepare_default())

    @app.on_startup
    async def start():
        if settings.run_workers:
            tasks.extend((asyncio.create_task(prepare()), asyncio.create_task(follow_events(b))))

    @app.on_shutdown
    async def stop():
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await b.close()

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
        except Exception:  # noqa: BLE001 - any failure means not ready
            return json({"status": "unavailable", "service": "binx"}, status_code=503)
        return {"status": "ok", "service": "binx", "version": VERSION}

    return app


app = create_app()
