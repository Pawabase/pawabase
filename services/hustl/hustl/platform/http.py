"""Small helpers the route modules share."""

from __future__ import annotations

import json
from typing import Any

from gatekit import actor, manage, require_service
from sillo import HttpContext
from sillo.auth import useAuth
from sillo.exceptions import HTTPException

NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,62}$"


class ManagementGate(useAuth):
    """A secret key that reaches the ``{env}`` of the path (any secret key when the path has none)."""

    async def authenticate(self, ctx: HttpContext) -> bool:
        env = (ctx.path_params or {}).get("env")
        if env is None:
            require_service(ctx)
        else:
            manage(ctx, env)
        return True


MANAGE = ManagementGate(required=False)
MANAGE_KEYS_OUTSIDE_ENV = ManagementGate(required=False)
SERVICE = ManagementGate(required=False)


async def audit(ctx: HttpContext, action: str, *, env: str | None = None, target: str = "", details: dict[str, Any] | None = None) -> None:
    from hustl.container import hustl_of

    await hustl_of(ctx).events.audit(env, action, target=target, actor=actor(ctx), details=details)


async def changed(ctx: HttpContext, env: str, action: str, target: str, details: dict[str, Any] | None = None) -> None:
    """A definition changed: drop what is loaded, say so on the event stream, and audit it."""
    from hustl.container import hustl_of

    hustl = hustl_of(ctx)
    await hustl.changed(env)
    await hustl.events.emit(env, action, {"name": target, **(details or {})}, actor=actor(ctx), subject=target)
    await audit(ctx, action, env=env, target=target, details=details)


def page_params(ctx: HttpContext, *, default: int = 50, maximum: int = 500) -> tuple[int, int]:
    try:
        limit = max(1, min(int(ctx.query_params.get("limit", default)), maximum))
        offset = max(0, int(ctx.query_params.get("offset", 0)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="limit and offset must be integers") from exc
    return limit, offset


def dump(instance: Any, *, exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """A model as JSON-ready data, without soft-delete bookkeeping."""
    # Columns only: to_dict() also walks relations, which are lazy awaitables on an instance whose relations were not fetched.
    data = {name: getattr(instance, name, None) for name in instance._meta.fields_db_projection}
    for key in ("deleted_at", *exclude):
        data.pop(key, None)
    for key, value in list(data.items()):
        if hasattr(value, "isoformat"):
            data[key] = value.isoformat()
    return data


def request_id(ctx: HttpContext) -> str | None:
    """The request's id: the one the middleware gave it, else the one it came with."""
    try:
        found = ctx.state.request_id
    except Exception:  # noqa: BLE001 - the state raises for a name nothing set
        found = None
    return found or ctx.headers.get("x-request-id")


def json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def truncate(value: Any, limit: int = 4000) -> Any:
    text = json.dumps(value, default=str)
    if len(text) <= limit:
        return json.loads(text)
    return {"truncated": True, "preview": text[:limit]}
