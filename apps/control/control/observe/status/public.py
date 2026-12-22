"""The public status page, the health of each part of the server, and the environment's liveness check."""

from __future__ import annotations

from gatekit import public
import asyncio
from typing import Any

from gatekit import current_context
from sillo import HttpContext, SilloApp, html, json
from sillo.exceptions import HTTPException
from tortoise import connections

from control.container import STATE_KEY, Control
from control.observe.status.service import page, render


def mount(app: SilloApp) -> None:
    n: Control = app.state[STATE_KEY]

    async def page_data() -> dict[str, Any]:
        data = await page()
        if data is None:
            raise HTTPException(status_code=404, detail="no public status page")
        return data

    @app.get("/status", exclude_from_schema=True)
    @public
    async def default_page(ctx: HttpContext):
        return html(render(await page_data()), headers={"cache-control": "public, max-age=15"})

    @app.get("/status.json", exclude_from_schema=True)
    @public
    async def page_json(ctx: HttpContext):
        return json(await page_data(), headers={"cache-control": "public, max-age=15", "access-control-allow-origin": "*"})

    async def run(name: str, check: Any) -> tuple[str, dict[str, Any]]:
        try:
            return name, {"ok": bool(await check())}
        except Exception as exc:
            return name, {"ok": False, "error": type(exc).__name__}

    @app.get("/v1/status", summary="Health of every part of the server", tags=["server"])
    async def services(ctx: HttpContext):
        async def database() -> bool:
            await connections.get("default").execute_query("SELECT 1")
            return True

        checks = {"database": database, "redis": (lambda: n.redis.ping()) if n.redis is not None else (lambda: True)}
        results = dict(await asyncio.gather(*(run(name, check) for name, check in checks.items())))
        return {"ok": all(r["ok"] for r in results.values()), "services": results}

    @app.get("/health", exclude_from_schema=True)
    async def health(ctx: HttpContext):
        return {"status": "ok", "service": "control"}

    @app.get("/health/v1", tags=["health"])
    async def project_health(ctx: HttpContext):
        if current_context(ctx) is None:
            raise HTTPException(status_code=401, detail="Authentication required")
        return {"status": "ok"}
