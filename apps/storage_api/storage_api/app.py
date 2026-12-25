"""StorageApi, the instance's storage API: ``uvicorn storage_api.app:app --port 35219``. It keeps no file on the instance.

``/storage/v1`` is for applications (and other services), ``/storage/v1/manage/buckets`` is for managing buckets and their objects.
"""

from __future__ import annotations

import asyncio
import logging

from gatekit import require_service, wire
from gatekit.database import database
from gatekit.leader import boot
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import Record
from tortoise import connections

from storage_api.buckets import routes as buckets
from storage_api.container import STATE_KEY, StorageApi
from storage_api.delivery import routes as delivery
from storage_api.links import admin_routes as links_admin
from storage_api.links import routes as links
from storage_api.objects import admin_routes as objects_admin
from storage_api.objects import routes as objects
from storage_api.settings import Settings
from storage_api.usage import insights, quotas

VERSION = "1.0.0"
MODEL_MODULES = ("storage_api.buckets.models", "storage_api.links.models", "storage_api.usage.models")
logger = logging.getLogger("storage_api")


def create_app(settings: Settings | None = None, *, storage_api: StorageApi | None = None) -> SilloApp:
    settings = settings or Settings()
    b = storage_api or StorageApi(settings)
    app = SilloApp(title="StorageApi", version=VERSION, description="Files with rules, for a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = b
    store = database(settings.database_url, generate_schemas=settings.generate_schemas, schema="storage")
    b.db = wire(app, service="storage_api", kit=b.kit, redis=b.redis, record=Record(store, model_modules=MODEL_MODULES))

    storage = Router(prefix="/storage/v1", tags=["storage"])
    for feature in (buckets, delivery, objects, links):  # delivery first: /object/public/… before /object/{bucket}/…
        feature.register(storage)
    manage = Router(prefix="/storage/v1/manage")
    for feature in (buckets, objects_admin, links_admin, insights):
        feature.register_manage(manage)
    app.mount_router(storage)
    app.mount_router(manage)

    @app.get("/internal/v1/storage/usage", summary="Bytes this instance holds in the object store", tags=["internal"])
    async def storage_usage(ctx: HttpContext):
        require_service(ctx)
        state = await b.states.load()
        total = 0
        for bucket in state.buckets:
            total += await quotas.bucket_bytes(b.storage.driver(state, bucket))
        return {"driver": settings.default_storage().get("driver"), "bytes": total, "truncated": False}

    tasks: list[asyncio.Task[None]] = []

    async def prepare() -> None:
        logger.info(await b.storage.prepare_default())

    @app.on_startup
    async def start():
        tasks.append(asyncio.create_task(prepare()))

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
            return json({"status": "unavailable", "service": "storage_api"}, status_code=503)
        return {"status": "ok", "service": "storage_api", "version": VERSION}

    return app


_boot = boot("storage_api")
app = create_app()
_boot.until_started(app)
