"""Reading query parameters and bodies, with a plain answer when they are wrong."""

from __future__ import annotations

import datetime as dt
from typing import Any

from sillo import HttpContext
from sillo.exceptions import HTTPException


def bad(text: str) -> HTTPException:
    return HTTPException(status_code=422, detail=text)


def integer(ctx: HttpContext, name: str, default: int, low: int, high: int) -> int:
    text = ctx.query_params.get(name)
    try:
        return max(low, min(high, int(text))) if text else default
    except ValueError:
        raise bad(f"{name} must be a number") from None


def minutes(ctx: HttpContext, default: int = 60) -> int:
    return integer(ctx, "minutes", default, 1, 400 * 1440)


def moment(ctx: HttpContext, name: str) -> dt.datetime | None:
    text = ctx.query_params.get(name)
    if not text:
        return None
    try:
        value = dt.datetime.fromisoformat(text)
    except ValueError:
        raise bad(f"{name} must be a time such as 2026-01-31T12:00:00Z") from None
    return value if value.tzinfo else value.replace(tzinfo=dt.UTC)


def window(ctx: HttpContext) -> tuple[dt.datetime, dt.datetime]:
    until = moment(ctx, "until") or dt.datetime.now(dt.UTC) + dt.timedelta(minutes=1)
    return moment(ctx, "since") or until - dt.timedelta(minutes=minutes(ctx, 1440)), until


async def body(ctx: HttpContext) -> dict[str, Any]:
    try:
        data = await ctx.json
    except ValueError:
        raise bad("The body must be JSON") from None
    if not isinstance(data, dict):
        raise bad("The body must be a JSON object")
    return data


def number(data: dict[str, Any], name: str, default: float | None = None, low: float = -1e15, high: float = 1e15) -> float:
    value = data.get(name, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= value <= high:
        raise bad(f"{name} must be a number between {low:g} and {high:g}")
    return value
