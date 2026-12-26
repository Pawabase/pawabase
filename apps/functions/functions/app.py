"""Functions: ``uvicorn functions.app:app --factory --port 37619``. One process: it keeps the runtime running beside it.

``/functions/v1/{name}`` calls a function and ``/webhooks/v1/{name}`` takes a message from another service. ``…/manage`` under each is for
Studio. ``/bridge`` and ``/internal`` are only reached from this server.
"""

from __future__ import annotations

from gatekit import wire
from sillo import HttpContext, Router, SilloApp, json

from functions.bridge import routes as bridge
from functions.calls import routes as calls
from functions.container import STATE_KEY, Functions
from functions.definitions import routes as definitions
from functions.events import routes as events
from functions.internal import routes as internal
from functions.jobs import routes as jobs
from functions.settings import Settings
from functions.triggers import routes as triggers
from functions.values import routes as values
from functions.webhooks.incoming import receive
from functions.webhooks.incoming import routes as incoming
from functions.webhooks.outgoing import routes as outgoing

VERSION = "1.1.0"
DESCRIPTION = "Your own code, run in a sandbox when it is called, when something happens, or by the clock."


def create_app(settings: Settings | None = None, *, functions: Functions | None = None) -> SilloApp:
    f = functions or Functions(settings or Settings())
    app = SilloApp(title="Functions", version=VERSION, description=DESCRIPTION, debug=f.settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = f
    wire(app, service="functions", kit=f.kit, redis=f.redis)

    manage_functions = Router(prefix="/functions/v1/manage")
    for feature in (definitions, values, triggers, events):
        feature.register(manage_functions)
    jobs.register(manage_functions, "/function-jobs", kind="function", tag="events", by="target")

    manage_webhooks = Router(prefix="/webhooks/v1/manage")
    for feature in (outgoing, incoming):
        feature.register(manage_webhooks)
    jobs.register(manage_webhooks, "/webhook-deliveries", kind="webhook", tag="webhooks", by="webhook")

    app.mount_router(manage_functions)  # before the public addresses, which would take "manage" for a name
    app.mount_router(manage_webhooks)
    for prefix, feature in (("/functions/v1", calls), ("/webhooks/v1", receive), ("/bridge", bridge), ("/internal/v1", internal)):
        router = Router(prefix=prefix)
        feature.register(router)
        app.mount_router(router)

    app.on_startup(f.start)
    app.on_shutdown(f.close)

    @app.get("/healthz", summary="Liveness", tags=["service"])
    async def healthz(ctx: HttpContext):
        if f.settings.spin and not await f.runtime.ready():
            return json({"status": "unavailable", "service": "functions"}, status_code=503)
        return {"status": "ok", "service": "functions", "version": VERSION}

    return app


app = create_app
