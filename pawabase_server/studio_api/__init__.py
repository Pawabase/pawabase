"""The Studio API: what Studio in the browser calls to manage one project, served by the server itself.

Studio's interface is a static application (Pawabase Cloud's dashboard carries it). It holds no credential of the server: it holds a token
Cloud signed for one project, and calls ``/studio/…`` on the project's API address with it. The server checks the token (:mod:`.gate`),
holds the request to the project's environments (:mod:`.scope`), and forwards it to its own management API in-process as Studio
(:mod:`.bridge`). Nothing is kept between requests.

========= ======================================================================================================
gate      the Cloud-signed project token, and the allow-list, on every request
session   ``GET /studio/session``: the project's runtime and environments, what Studio opens with
bridge    ``/studio/api/<target>/…``: the platform's services, objects, the API explorer
console   the realtime console's ticket (``/studio/envs/{env}/realtime/ticket``) and its WebSocket relay
health    ``/studio/status``: the status lights
========= ======================================================================================================
"""

from __future__ import annotations

from typing import Any

from sillo import HttpContext, SilloApp
from sillo.responses import JSONResponse
from sillo.security import CorsConfig, CORSMiddleware

from pawabase_server.core import cluster
from pawabase_server.core.clients import ServiceClient, ServiceError
from pawabase_server.core.service import create_service
from pawabase_server.settings import Settings
from pawabase_server.studio_api import bridge, console, health
from pawabase_server.studio_api.gate import SESSION, StudioTokenGate
from pawabase_server.studio_api.scope import ProjectScope, narrow_runtime
from pawabase_server.studio_api.support import error_response

PREFIX = "/studio/"


def create_studio_api(
    app: SilloApp, settings: Settings, *, client: ServiceClient | None = None
) -> Any:
    """The Studio API for the public listener, managing *app* (the application the internal listener serves).

    Args:
        client: A prepared client for the server, instead of one that calls *app* in-process (tests).
    """
    core = client or ServiceClient(
        f"http://127.0.0.1:{settings.internal_port}",
        secret=settings.internal_secret,
        issuer="studio",
        # Some management calls run long: migrating a large table, restoring a backup.
        timeout=120.0,
        app=app,
    )
    studio = create_service(
        "studio",
        settings,
        title="Pawabase Studio API",
        description="What Studio in the browser calls to manage one project.",
        docs=[],
    )

    @studio.get(SESSION, exclude_from_schema=True)
    async def session(ctx: HttpContext):
        """What Studio opens with: this project's record and environments, and the address its applications call."""
        try:
            runtime = await core.request("GET", "/platform/v1/runtime")
        except ServiceError as exc:
            return error_response(exc)
        runtime = narrow_runtime(runtime, ctx.scope["studio_project"])
        return JSONResponse(
            {
                "runtime": runtime,
                "envs": runtime["environments"],
                "confined": True,
                "runtime_name": settings.project_name,
                "gateway_url": settings.public_gateway_url,
            },
            headers={"Cache-Control": "no-store"},
        )

    console.register(
        studio,
        secret=settings.internal_secret,
        server_url=f"http://127.0.0.1:{settings.internal_port}",
        prefix="/studio",
    )
    health.register(studio, core)
    scope = ProjectScope(core)
    # Another server process made or removed an environment of this project: forget what this one knows of it too.
    cluster.of(app).on(
        "studio.scope.forget", lambda payload: scope.forget(payload.get("project", ""))
    )
    bridge.register(studio, core, scope)

    async def close() -> None:
        await core.close()

    app.shutdown_handlers.append(close)

    gate = StudioTokenGate(studio, settings.studio_api_secret, scope)
    origins = [o.strip() for o in settings.studio_origins.split(",") if o.strip()] or ["*"]
    cors = CORSMiddleware(
        CorsConfig(
            allow_origins=origins,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"],
            allow_headers=["authorization", "content-type", "accept", "range", "if-none-match"],
            expose_headers=[
                "content-range",
                "accept-ranges",
                "content-disposition",
                "etag",
                "x-request-id",
            ],
            allow_credentials=False,
            max_age=600,
        )
    )
    cors.app = gate
    return cors


class StudioRouter:
    """The public listener's entry: ``/studio/…`` to the Studio API, everything else (and the lifespan) to *public*."""

    def __init__(self, public: Any, studio: Any) -> None:
        self.public = public
        self.studio = studio

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and scope.get("path", "").startswith(PREFIX):
            await self.studio(scope, receive, send)
            return
        await self.public(scope, receive, send)
