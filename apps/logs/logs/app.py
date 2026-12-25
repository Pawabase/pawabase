"""The log service: ``uvicorn logs.app:app``.

``/v1`` answers Studio (the front door sends ``/logs/v1`` here), ``/ingest/v1`` takes what the instance's services send."""

from __future__ import annotations

from gatekit.setup import settle_when_started
from sillo import HttpContext, SilloApp

from logs.core import STATE, Core
from logs.routes import sending, watching
from logs.settings import Settings, load

VERSION = "1.0.0"


def create_app(settings: Settings | None = None) -> SilloApp:
    settings = settings or load()
    core = Core(settings)
    app = SilloApp(title="Pawabase logs", version=VERSION, description="Requests, errors, logs and traces of this project.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE] = core
    app.on_startup(core.start)
    settle_when_started(app)
    app.on_shutdown(core.close)

    @app.get("/healthz")
    async def health(ctx: HttpContext):
        await core.pool.fetchval("SELECT 1")
        return {"status": "ok", "version": VERSION, "leading": core.leading}

    for module in (watching, sending):
        app.mount_router(module.router)
    return app


app = create_app()
