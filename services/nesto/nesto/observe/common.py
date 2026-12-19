"""What observe's routes share: recording a change, reading numbers from the query, showing a row."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from gatekit import actor
from sillo import HttpContext
from sillo.exceptions import HTTPException

from nesto.container import nesto_of

LONGEST_WINDOW = 30 * 24 * 60


def aware(moment: Any) -> datetime | None:
    """A datetime, or the ISO text other services send one as, with its time zone. ``None`` when there is none."""
    if isinstance(moment, str):
        try:
            moment = datetime.fromisoformat(moment.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(moment, datetime):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def audit(ctx: HttpContext, action: str, *, env: str | None = None, target: str = "", details: dict[str, Any] | None = None) -> None:
    await nesto_of(ctx).events.audit(env, action, target=target, actor=actor(ctx), details=details)


def dump(instance: Any, *, exclude: tuple[str, ...] = ()) -> dict[str, Any]:
    """A row as JSON-ready data, without soft-delete bookkeeping: one of nesto's own, or one another service sent."""
    meta = getattr(instance, "_meta", None) if not isinstance(instance, dict) else None
    if meta is not None:
        data = {name: getattr(instance, name, None) for name in meta.fields_db_projection}
    else:
        data = dict(instance)
    for key in ("deleted_at", *exclude):
        data.pop(key, None)
    return {key: value.isoformat() if hasattr(value, "isoformat") else value for key, value in data.items()}


def page_params(ctx: HttpContext, *, default: int = 50, maximum: int = 500) -> tuple[int, int]:
    try:
        limit = max(1, min(int(ctx.query_params.get("limit", default)), maximum))
        offset = max(0, int(ctx.query_params.get("offset", 0)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="limit and offset must be integers") from exc
    return limit, offset


def minutes_param(ctx: HttpContext, default: int = 60, *, least: int = 1, most: int = LONGEST_WINDOW, status: int = 422, text: str = "a whole number") -> int:
    try:
        return max(least, min(int(ctx.query_params.get("minutes") or default), most))
    except ValueError:
        raise HTTPException(status_code=status, detail=f"minutes must be {text}") from None
