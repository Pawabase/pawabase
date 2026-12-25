"""Studio's door into the instance: a Cloud-signed project token, then the bridge to the service that owns the path."""

from __future__ import annotations

from sillo import HttpContext, SilloApp
from sillo.responses import JSONResponse
from sillo.security import CorsConfig, CORSMiddleware

from control.container import STATE_KEY, Control
from control.control.services import ServiceError
from control.control.studio import bridge, console, health
from control.control.studio.core import core_of
from control.control.studio.gate import SESSION, StudioTokenGate
from control.control.studio.scope import ProjectScope, narrow_runtime
from control.control.studio.support import error_response


def mount(app: SilloApp) -> None:
    n: Control = app.state[STATE_KEY]
    core = core_of(n)
    scope = ProjectScope(core)

    @app.get(SESSION, exclude_from_schema=True)
    async def session(ctx: HttpContext):
        """What Studio opens with: this project's record, and the address its applications call."""
        try:
            runtime = await core.request("GET", "/platform/v1/runtime")
        except ServiceError as exc:
            return error_response(exc)
        runtime = narrow_runtime(runtime, ctx.scope["studio_project"])
        return JSONResponse(
            {
                "runtime": runtime,
                "confined": True,
                "runtime_name": n.settings.project_name,
                "gateway_url": n.settings.public_url,
                "off": sorted({part.strip() for part in n.settings.off.split(",") if part.strip()}),
            },
            headers={"Cache-Control": "no-store"},
        )

    console.register(app, secret=n.settings.secret, server_url=n.settings.realtime_url, service_key=n.settings.service_key, prefix="/studio")
    health.register(app, core)
    bridge.register(app, core, scope)

    app.use(StudioTokenGate, raw=True, public_keys=n.settings.edge_public_keys, project=n.settings.project_ref, scope=scope)
    if not n.settings.edge_public_keys:  # behind the edge, it answers CORS (a second answer would make two Allow-Origin headers, which browsers refuse)
        origins = [o.strip() for o in n.settings.studio_origins.split(",") if o.strip()] or ["*"]
        app.use(
            CORSMiddleware(
                config=CorsConfig(
                    allow_origins=origins,
                    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
                    allow_headers=["authorization", "content-type", "accept", "range", "if-none-match"],
                    expose_headers=["content-range", "accept-ranges", "content-disposition", "etag", "x-request-id"],
                    allow_credentials=False,
                    max_age=600,
                )
            )
        )
