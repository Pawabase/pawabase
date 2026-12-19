"""Helpers shared by the management routes (``/platform/v1/envs/{env}/…``)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from gatekit import actor, manage
from sillo import HttpContext
from sillo.exceptions import HTTPException

if TYPE_CHECKING:
    from mindr.container import Mindr

__all__ = ["MANAGE", "NAME_PATTERN", "actor", "audit", "changed", "dump", "get_environment", "invalid", "page_params"]

NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,62}$"


class _Gate:
    """A secret key that reaches the path's environment, as ``auth=`` on a route."""

    async def authenticate(self, ctx: HttpContext) -> bool:
        manage(ctx, ctx.path_params["env"])
        return True


MANAGE = _Gate()


def invalid(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


async def get_environment(env: str) -> str:
    """The environment named in the path. The gate already held the key to it; an empty name is refused."""
    if not env:
        raise HTTPException(status_code=404, detail="no environment")
    return env


async def audit(ctx: HttpContext, action: str, *, env: str, target: str = "", details: dict[str, Any] | None = None) -> None:
    await _platform(ctx).events.audit(env, action, target=target, actor=actor(ctx), details=details)


async def changed(ctx: HttpContext, env: str, action: str, target: str) -> None:
    """A definition changed (``agents.created``): say so on the event stream, and audit it."""
    await _platform(ctx).events.emit(env, action, {"name": target}, actor=actor(ctx), subject=target)
    await audit(ctx, action, env=env, target=target)


def _platform(ctx: HttpContext) -> Mindr:
    return ctx.base_app.state["mindr"]


def page_params(ctx: HttpContext, *, default: int = 50, maximum: int = 500) -> tuple[int, int]:
    try:
        limit = max(1, min(int(ctx.query_params.get("limit", default)), maximum))
        offset = max(0, int(ctx.query_params.get("offset", 0)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="limit and offset must be integers") from exc
    return limit, offset


def dump(instance: Any) -> dict[str, Any]:
    """A row's columns as JSON-ready data, without soft-delete bookkeeping."""
    data = {name: getattr(instance, name, None) for name in instance._meta.fields_db_projection if name != "deleted_at"}
    return {k: v.isoformat() if hasattr(v, "isoformat") else v for k, v in data.items()}
