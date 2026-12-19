"""Who may call control's routes, and the environments they name."""

from __future__ import annotations

import json
from typing import Any

from gatekit import PlatformContext, manage, require_service
from sillo import HttpContext
from sillo.exceptions import HTTPException

from nesto.container import Nesto
from nesto.control.services import ServiceError, services_of

REGISTRY = "pawabase:environments"
NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,62}$"
KEY_OUTSIDE_ENVIRONMENT = "This API key reaches some of the project's environments only. This needs a key that reaches them all."


async def environments(n: Nesto, *, env: str = "") -> list[dict[str, Any]]:
    """The registry, as kessi keeps it."""
    return list((await services_of(n).call("GET", "/platform/v1/envs", env=env, service="kessi"))["data"])


async def get_environment(n: Nesto, env: str) -> dict[str, Any]:
    """One environment with its ``settings`` and ``auth``. 404 when there is none of that name."""
    try:
        return await services_of(n).call("GET", f"/platform/v1/envs/{env}", env=env, service="kessi")
    except ServiceError as exc:
        # A key is refused for an environment that does not exist before its path is looked at.
        if exc.status in (401, 403, 404):
            raise HTTPException(status_code=404, detail=f"no environment {env!r}") from exc
        raise


async def settings_of(n: Nesto, env: str) -> dict[str, Any] | None:
    """An environment's settings, from the registry kessi keeps in Redis (read on every public request), else from kessi."""
    if n.redis is not None:
        raw = await n.redis.hget(REGISTRY, env)
        if raw:
            return json.loads(raw).get("settings") or {}
    try:
        return (await get_environment(n, env)).get("settings") or {}
    except HTTPException:
        return None


async def open_environment(ctx: HttpContext, n: Nesto, env: str) -> dict[str, Any]:
    """The first line of a route under ``/platform/v1/envs/{env}``: the key reaches it, and it exists."""
    manage(ctx, env)
    return await get_environment(n, env)


async def sibling(ctx: HttpContext, n: Nesto, name: str) -> dict[str, Any]:
    """Another environment a request names, held to the same key."""
    manage(ctx, name)
    return await get_environment(n, name)


async def manage_instance(ctx: HttpContext, n: Nesto) -> PlatformContext:
    """For routes that act on every environment: a secret key confined to some of them is refused."""
    context = require_service(ctx)
    missing = {e["name"] for e in await environments(n, env=context.env)} - set(context.environments or (context.env,))
    if missing:
        raise HTTPException(status_code=403, detail=KEY_OUTSIDE_ENVIRONMENT)
    return context
