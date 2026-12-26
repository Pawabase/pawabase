"""Functions: ``uvicorn functions.app:app --port 37619``. One process: it keeps the runtime running beside it."""

from __future__ import annotations

from gatekit import wire
from sillo import HttpContext, SilloApp, json

from functions import automation, bridge
from functions.routes import mount
from functions.service import STATE_KEY, Functions
from functions.settings import Settings
from functions.webhooks import routes as webhooks

VERSION = "1.1.0"


def create_app(settings: Settings | None = None, *, functions: Functions | None = None) -> SilloApp:
    f = functions or Functions(settings or Settings())
    app = SilloApp(title="Functions", version=VERSION, description="Your own code, run in a sandbox when it is called, when something happens, or by the clock.", debug=f.settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = f
    wire(app, service="functions", kit=f.kit, redis=f.redis)
    mount(app, automation.register)
    webhooks.mount(app)
    bridge.mount(app, f)
    app.on_startup(f.start)
    app.on_shutdown(f.close)

    @app.get("/healthz", summary="Liveness", tags=["service"])
    async def healthz(ctx: HttpContext):
        if f.settings.spin and not await f.runtime.ready():
            return json({"status": "unavailable", "service": "functions"}, status_code=503)
        return {"status": "ok", "service": "functions", "version": VERSION}

    return app


app = create_app
