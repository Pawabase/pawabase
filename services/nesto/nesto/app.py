"""Nesto, the instance's central API: ``uvicorn nesto.app:app --port 31748``. Features live in its domains; see ``container.Domain``."""

from __future__ import annotations

import asyncio

from gatekit import wire
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import DatabaseConfig, Record
from tortoise import connections

from nesto.container import STATE_KEY, Nesto
from nesto.control import domain as control
from nesto.delivery import domain as delivery
from nesto.observe import domain as observe
from nesto.settings import Settings

VERSION = "1.0.0"
DOMAINS = (observe, delivery, control)


def create_app(settings: Settings | None = None, *, nesto: Nesto | None = None) -> SilloApp:
    settings = settings or Settings()
    n = nesto or Nesto(settings)
    app = SilloApp(title="Nesto", version=VERSION, description="The central API of a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = n
    models = tuple(path for domain in DOMAINS for path in domain.models)
    database = DatabaseConfig(url=settings.database_url, generate_schemas=settings.generate_schemas)
    n.db = wire(app, service="nesto", kit=n.kit, redis=n.redis, record=Record(database, model_modules=models) if models else None)
    platform = Router(prefix="/platform/v1")
    for domain in DOMAINS:
        for prepare in domain.setup:
            prepare(n)
        for register in domain.platform:
            register(platform)
        for mount in domain.mounts:
            mount(app)
    app.mount_router(platform)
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
            return json({"status": "unavailable", "service": "nesto"}, status_code=503)
        return {"status": "ok", "service": "nesto", "version": VERSION}

    return app


app = create_app()
