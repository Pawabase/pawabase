"""Control, the instance's central API: ``uvicorn control.app:app --port 31748``. Features live in its domains; see ``container.Domain``."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from gatekit import open_routes, public, wire
from gatekit.database import database
from gatekit.leader import boot, elected
from sillo import HttpContext, Router, SilloApp, json
from sillo.record import Record
from tortoise import connections

from control import manage
from control.container import STATE_KEY, Control
from control.control import domain as control
from control.delivery import domain as delivery
from control.observe import domain as observe
from control.settings import Settings

VERSION = "1.0.0"
DOMAINS = (observe, delivery, control)
SERVICES = ("idhub", "tablo", "storage_api", "realtime", "mail", "functions")


def create_app(settings: Settings | None = None, *, control: Control | None = None) -> SilloApp:
    settings = settings or Settings()
    n = control or Control(settings)
    app = SilloApp(title="Control", version=VERSION, description="The central API of a Pawabase instance.", debug=settings.debug, trailing_slash="ignore")
    app.state[STATE_KEY] = n
    models = tuple(path for domain in DOMAINS for path in domain.models)
    store = database(settings.database_url, generate_schemas=settings.generate_schemas, schema="control")
    n.db = wire(app, service="control", kit=n.kit, redis=n.redis, record=Record(store, model_modules=models) if models else None)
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
        if settings.run_workers and elected("control"):
            tasks.extend(asyncio.create_task(loop(n)) for domain in DOMAINS for loop in domain.loops)

    @app.on_shutdown
    async def stop():
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await n.close()

    listed: dict[str, Any] = {"until": 0.0, "routes": []}

    @app.get("/.well-known/pawabase-open-routes", exclude_from_schema=True)
    @public
    async def open_list(ctx: HttpContext):
        """Every route of the instance that works without a key, as the services declare them. The edge reads this to know what to let through.
        Held for a minute (a few seconds after a service did not answer), so asking often costs the services nothing."""
        if time.monotonic() >= listed["until"]:
            found = set(open_routes(app)) | {"GET /healthz/{service}"}  # the front serves the health checks, one per service
            complete = True
            for service in filter(n.has, SERVICES):
                try:
                    reply = await n.call(service, "GET", "/internal/v1/open-routes")
                    reply.raise_for_status()
                    found.update(reply.json().get("routes", []))
                except (httpx.HTTPError, ValueError):
                    complete = False
            listed["routes"] = sorted(found)
            listed["until"] = time.monotonic() + (60 if complete else 5)
        return {"routes": listed["routes"]}

    @app.get("/healthz", summary="Liveness and database reachability", tags=["service"])
    async def healthz(ctx: HttpContext):
        try:
            await connections.get("default").execute_query("SELECT 1")
        except Exception:  # noqa: BLE001 - any failure means not ready
            return json({"status": "unavailable", "service": "control"}, status_code=503)
        return {"status": "ok", "service": "control", "version": VERSION}

    @app.get("/studio/v1/capabilities", summary="What this server offers Studio", tags=["service"], exclude_from_schema=True)
    async def capabilities(ctx: HttpContext):
        """Studio asks first, then shows only what exists here. ``mode`` is ``cloud`` when Pawabase Cloud signs this project's tokens."""
        cloud = settings.studio_mode != "self-hosted"
        return {
            "mode": "cloud" if cloud else "self-hosted",
            "version": VERSION,
            "project": settings.project_name,
            "features": {
                "tables": True, "sql": True, "auth": True, "storage": True, "realtime": True, "functions": n.has("functions"),
                "logs": True, "keys": True, "code": True, "mail": n.has("mail"), "api_docs": True, "history": True,
                "organizations": cloud, "billing": cloud, "backups": cloud, "support": cloud, "domains": cloud,
            },
        }

    return app


_boot = boot("control")
app = create_app()
_boot.until_started(app)
