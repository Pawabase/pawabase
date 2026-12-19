"""The public status page, the health of each part of the server, and the environment's liveness check."""

from __future__ import annotations

import asyncio
from typing import Any

from gatekit import current_context
from sillo import HttpContext, SilloApp, html
from sillo.exceptions import HTTPException
from tortoise import connections

from nesto.container import STATE_KEY, Nesto
from nesto.observe.status.service import page, render


def mount(app: SilloApp) -> None:
    n: Nesto = app.state[STATE_KEY]

    async def page_data(env: str | None) -> dict[str, Any]:
        data = await page(env)
        if data is None:
            raise HTTPException(status_code=404, detail="no public status page")
        return data

    @app.get("/status", exclude_from_schema=True)
    async def default_page(ctx: HttpContext):
        return html(render(await page_data(None)))

    @app.get("/status/{env}", exclude_from_schema=True)
    async def environment_page(ctx: HttpContext, env: str):
        """The page, or its data as JSON when the name ends in ``.json``."""
        if env.endswith(".json"):
            return await page_data(env.removesuffix(".json"))
        return html(render(await page_data(env)))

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
        return {"status": "ok", "service": "nesto"}

    @app.get("/health/v1", tags=["health"])
    async def env_health(ctx: HttpContext, environment: str | None = None):
        context = current_context(ctx)
        if context is None or (environment and context.env != environment):
            raise HTTPException(status_code=401, detail="Authentication required")
        return {"status": "ok", "env": context.env}
