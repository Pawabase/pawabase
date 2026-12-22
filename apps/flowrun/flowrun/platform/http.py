"""Small helpers the route modules share."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from gatekit import actor, manage
from sillo import HttpContext
from sillo.auth import useAuth
from sillo.exceptions import HTTPException

NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,62}$"


class ManagementGate(useAuth):
    """A secret key."""

    async def authenticate(self, ctx: HttpContext) -> bool:
        manage(ctx)
        return True


MANAGE = ManagementGate(required=False)
SERVICE = MANAGE


async def audit(ctx: HttpContext, action: str, *, target: str = "", details: dict[str, Any] | None = None) -> None:
    from flowrun.container import flowrun_of

    await flowrun_of(ctx).events.audit(action, target=target, actor=actor(ctx), details=details)


async def changed(ctx: HttpContext, action: str, target: str, details: dict[str, Any] | None = None) -> None:
    """A definition changed: drop what is loaded, say so on the event stream, and audit it."""
    from flowrun.container import flowrun_of

    flowrun = flowrun_of(ctx)
    await flowrun.changed()
    await flowrun.events.emit(action, {"name": target, **(details or {})}, actor=actor(ctx), subject=target)
    await audit(ctx, action, target=target, details=details)


def page_params(ctx: HttpContext, *, default: int = 50, maximum: int = 500) -> tuple[int, int]:
    try:
        limit = max(1, min(int(ctx.query_params.get("limit", default)), maximum))
        offset = max(0, int(ctx.query_params.get("offset", 0)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="limit and offset must be integers") from exc
    return limit, offset


def narrow(ctx: HttpContext, query: Any, *fields: str) -> Any:
    """*query* kept to the rows the caller asked for: those named fields equal to what was sent, and ``since`` / ``updated_since``.

    The database does the choosing, so a request id or a day's window is one indexed query rather than every row sent over to be sorted out.
    """
    asked = ctx.query_params
    for name in fields:
        if asked.get(name):
            query = query.filter(**{name: asked[name]})
    for param, column in (("since", "created_at"), ("updated_since", "updated_at")):
        if asked.get(param):
            try:
                stamp = datetime.fromisoformat(asked[param].replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"{param} must be an ISO date and time") from exc
            query = query.filter(**{f"{column}__gte": stamp})
    return query


async def total_if_asked(ctx: HttpContext, query: Any) -> dict[str, int] | None:
    """``{"total": n}`` when the caller sent ``count=1``: how many rows match, without sending them."""
    if ctx.query_params.get("count") in ("1", "true"):
        return {"total": await query.count()}
    return None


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
