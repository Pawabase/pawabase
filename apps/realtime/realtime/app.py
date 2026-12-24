"""Realtime, the instance's realtime service: ``uvicorn realtime.app:app --port 41827``.

``/realtime/v1`` is for apps (the socket, server-sent events, publishing, presence and history over HTTP), ``/internal/v1`` for the other
services and Studio (publishing past the rules, inspecting connections), and ``/realtime/v1/manage/realtime-channels`` manages rules.
"""

from __future__ import annotations

from gatekit import wire
from gatekit.database import database
from gatekit.leader import boot
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import Record
from tortoise import connections

from realtime.channels import routes as channel_routes
from realtime.connections import socket, sse
from realtime.container import STATE_KEY, RealtimeService
from realtime.hub import Realtime
from realtime.inspection import routes as inspection_routes
from realtime.messaging import routes as messaging_routes
from realtime.settings import Settings

VERSION = "1.0.0"
MODEL_MODULES = ("realtime.channels.models", "realtime.messaging.models", "realtime.usage.models")


def register_routes(app: SilloApp, realtime: RealtimeService) -> None:
    """The realtime routes, which need no database of their own."""
    socket.register(app, realtime)
    sse.register(app, realtime)
    messaging_routes.register(app, realtime)
    inspection_routes.register(app, realtime)


def create_app(settings: Settings | None = None, *, realtime: RealtimeService | None = None) -> SilloApp:
    settings = settings or Settings()
    p = realtime or RealtimeService(settings)
    app = SilloApp(title="Realtime", version=VERSION, description="Realtime for a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = p
    store = database(settings.database_url, generate_schemas=settings.generate_schemas, schema="realtime")
    p.db = wire(app, service="realtime", kit=p.kit, redis=p.redis, record=Record(store, model_modules=MODEL_MODULES))
    register_routes(app, p.realtime)
    manage = Router(prefix="/realtime/v1/manage")
    channel_routes.register(manage, p.realtime)
    app.mount_router(manage)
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
            return json({"status": "unavailable", "service": "realtime"}, status_code=503)
        return {"status": "ok", "service": "realtime", "version": VERSION, "connections": len(p.realtime.connections)}

    return app


_boot = boot("realtime")
app = create_app()
_boot.until_started(app)
