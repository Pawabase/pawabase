"""Control, the instance's central API: ``uvicorn control.app:app --port 31748``. Features live in its domains; see ``container.Domain``."""

from __future__ import annotations

import asyncio

from gatekit import wire
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import DatabaseConfig, Record
from tortoise import connections

from control import manage
from control.container import STATE_KEY, Control
from control.control import domain as control
from control.delivery import domain as delivery
from control.observe import domain as observe
from control.settings import Settings

VERSION = "1.0.0"
DOMAINS = (observe, delivery, control)


def create_app(settings: Settings | None = None, *, control: Control | None = None) -> SilloApp:
    settings = settings or Settings()
    n = control or Control(settings)
    app = SilloApp(title="Control", version=VERSION, description="The central API of a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = n
    models = tuple(path for domain in DOMAINS for path in domain.models)
    database = DatabaseConfig(url=settings.database_url, generate_schemas=settings.generate_schemas)
    n.db = wire(app, service="control", kit=n.kit, redis=n.redis, record=Record(database, model_modules=models) if models else None)
    for domain in DOMAINS:
        for prepare in domain.setup:
            prepare(n)
        area = Router(prefix=domain.manage)
        for register in domain.platform:
            register(area)
        for route in area.routes:
            first = [part for part in str(route.raw_path).removeprefix(domain.manage).split("/") if part][:1]
            manage.CONTROL_AREAS.setdefault(first[0] if first else "", domain.manage)
        for mount in domain.mounts:
            mount(app)
        app.mount_router(area)
    # Control's Studio bridge currently registers path strings via SilloApp.add_route; drop them so routing can match.
    app.router.routes[:] = [route for route in app.router.routes if hasattr(route, "match")]
    tasks: list[asyncio.Task[None]] = []

    @app.on_startup
    async def start():
        if settings.run_workers:
            tasks.extend(asyncio.create_task(loop(n)) for domain in DOMAINS for loop in domain.loops)

    @app.on_shutdown
    async def stop():
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await n.close()

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
        except Exception:  # noqa: BLE001 - any failure means not ready
            return json({"status": "unavailable", "service": "control"}, status_code=503)
        return {"status": "ok", "service": "control", "version": VERSION}

    return app


app = create_app()
