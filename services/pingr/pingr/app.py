"""Pingr, the instance's realtime service: ``uvicorn pingr.app:app --port 41827``.

``/realtime/v1`` is for apps (the socket, server-sent events, publishing, presence and history over HTTP), ``/internal/v1`` for the other
services and Studio (publishing past the rules, inspecting connections), and ``/platform/v1/envs/{env}/realtime-channels`` manages rules.
"""

from __future__ import annotations

from gatekit import wire
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import DatabaseConfig, Record
from tortoise import connections

from pingr.channels import routes as channel_routes
from pingr.connections import socket, sse
from pingr.container import STATE_KEY, Pingr
from pingr.hub import Realtime
from pingr.inspection import routes as inspection_routes
from pingr.messaging import routes as messaging_routes
from pingr.settings import Settings

VERSION = "1.0.0"
MODEL_MODULES = ("pingr.channels.models", "pingr.messaging.models", "pingr.usage.models")


def register_routes(app: SilloApp, realtime: Realtime) -> None:
    """The realtime routes, which need no database of their own."""
    socket.register(app, realtime)
    sse.register(app, realtime)
    messaging_routes.register(app, realtime)
    inspection_routes.register(app, realtime)


def create_app(settings: Settings | None = None, *, pingr: Pingr | None = None) -> SilloApp:
    settings = settings or Settings()
    p = pingr or Pingr(settings)
    app = SilloApp(title="Pingr", version=VERSION, description="Realtime for a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = p
    database = DatabaseConfig(url=settings.database_url, generate_schemas=settings.generate_schemas)
    p.db = wire(app, service="pingr", kit=p.kit, redis=p.redis, record=Record(database, model_modules=MODEL_MODULES))
    register_routes(app, p.realtime)
    platform = Router(prefix="/platform/v1")
    channel_routes.register(platform, p.realtime)
    app.mount_router(platform)
    app.on_startup(p.start)
    app.on_shutdown(p.stop)

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
            if p.redis is not None:
                await p.redis.ping()
            ready = not p.realtime.draining
        except Exception:  # noqa: BLE001 - any failure means not ready
            ready = False
        if not ready:
            return json({"status": "unavailable", "service": "pingr"}, status_code=503)
        return {"status": "ok", "service": "pingr", "version": VERSION, "connections": len(p.realtime.connections)}

    return app


app = create_app()
