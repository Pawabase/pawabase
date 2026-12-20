"""Ai, the instance's AI service: ``uvicorn ai.app:app --port 52861``."""

from __future__ import annotations

import asyncio
import contextlib

from gatekit import wire
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import DatabaseConfig, Record
from tortoise import connections

from ai.agents import manage as agents_manage
from ai.agents import routes as agent_routes
from ai.agents import setup as agents_setup
from ai.builder import routes as builder_routes
from ai.builder import schedule_loop
from ai.builder import setup as builder_setup
from ai.container import STATE_KEY, Ai
from ai.gateway import manage as ai_manage
from ai.gateway import routes as ai_routes
from ai.knowledge import prepare as knowledge_prepare
from ai.knowledge import setup as knowledge_setup
from ai.platform import definitions
from ai.settings import Settings

VERSION = "1.0.0"

MODEL_MODULES = (
    "ai.gateway.models",
    "ai.connections.models",
    "ai.agents.models",
    "ai.knowledge.models",
    "ai.builder.models",
    "ai.platform.models",
)


def create_app(settings: Settings | None = None, *, ai: Ai | None = None) -> SilloApp:
    settings = settings or Settings()
    m = ai or Ai(settings)
    app = SilloApp(title="Ai", version=VERSION, description="AI for a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = m
    m.app = app
    m.db = wire(
        app, service="ai", kit=m.kit, redis=m.redis,
        record=Record(DatabaseConfig(url=settings.database_url, generate_schemas=settings.generate_schemas), model_modules=MODEL_MODULES),
    )  # fmt: skip

    agents_setup(m)
    knowledge_setup(m)
    builder_setup(m)

    ai = Router(prefix="/ai/v1", tags=["ai"])
    ai_routes.register(ai, m)
    agent_routes.add_routes(ai, m)
    platform = Router(prefix="/ai/v1/manage", tags=["manage"])
    ai_manage.register(platform, m)
    agents_manage.register(platform, m)
    builder_routes.register(platform, m)
    definitions.register(platform, m)
    for router in (ai, platform):
        app.mount_router(router)

    tasks: list[asyncio.Task[None]] = []

    @app.on_startup
    async def start():
        await knowledge_prepare(m)
        if settings.run_workers:
            tasks.append(asyncio.create_task(m.jobs.loop()))
        if settings.run_scheduler:
            tasks.append(asyncio.create_task(schedule_loop(m)))

    @app.on_shutdown
    async def stop():
        for task in tasks:
            task.cancel()
        with contextlib.suppress(BaseException):
            await asyncio.gather(*tasks, return_exceptions=True)
        await m.close()

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
        except Exception:  # noqa: BLE001
            return json({"status": "unavailable", "service": "ai"}, status_code=503)
        return {"status": "ok", "service": "ai", "version": VERSION}

    return app


app = create_app()
