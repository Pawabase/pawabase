"""What control's routes share."""

from __future__ import annotations

from typing import Any

from gatekit import actor
from sillo import HttpContext
from sillo.exceptions import HTTPException

from nesto.container import nesto_of
from nesto.control.definitions.client import problem_text
from nesto.control.services import ServiceError


async def audit(ctx: HttpContext, action: str, *, env: str | None = None, target: str = "", details: dict[str, Any] | None = None) -> None:
    await nesto_of(ctx).events.audit(env, action, target=target, actor=actor(ctx), details=details)


def service_failed(exc: ServiceError) -> HTTPException:
    """Another service's refusal, as this route's."""
    body = exc.body
    detail = body.get("detail", body) if isinstance(body, dict) else problem_text(exc)
    return HTTPException(status_code=exc.status, detail=detail)
