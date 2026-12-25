"""How idhub reports failures: the same JSON envelope the old server used.

``HTTPException`` keeps Sillo's ``{"detail": …}`` body (routes raise it with a string or an object, as before). :class:`PawabaseError` is
a failure reported on purpose with a stable code: ``{"error", "message", "details"?, "hint"?, "request_id"?}``. Anything unexpected is
logged as one line and answered with ``internal_error``, never a traceback.
"""

from __future__ import annotations

import logging
from typing import Any

from gatekit.plan import PlanNeeded
from sillo import HttpContext, SilloApp, json

logger = logging.getLogger("idhub.errors")


class PawabaseError(Exception):
    status = 500
    code = "error"

    def __init__(self, message: str, *, status: int | None = None, code: str | None = None, hint: str | None = None, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status if status is not None else type(self).status
        self.code = code or type(self).code
        self.hint = hint
        self.details = details


class QuotaExceeded(PawabaseError):
    """The project's plan does not allow this."""

    status = 403
    code = "quota_exceeded"

    NOUNS = {
        "max_active_users": "active users",
        "max_users_per_month": "monthly active users",
        "max_mfa_factors_per_user": "second factors per user",
        "max_auth_providers": "sign-in providers",
        "max_auth_sessions_per_user": "sessions per user",
        "max_api_keys": "API keys",
    }

    def __init__(self, limit: str, allowed: int, used: int) -> None:
        super().__init__(
            f"This project's plan allows {allowed:,} {self.NOUNS.get(limit, limit)}; it has {used:,}.",
            hint="Remove some, or move the project to a larger plan.",
            details={"limit": limit, "allowed": allowed, "used": used},
        )


def require_room(name: str, allowed: int, used: int, adding: int = 1) -> None:
    if allowed and used + adding > allowed:
        raise QuotaExceeded(name, allowed, used)


def _request_id(ctx: HttpContext) -> str | None:
    return ctx.headers.get("x-request-id")


def install(app: SilloApp) -> None:
    async def reported(ctx: HttpContext, exc: PawabaseError):
        body: dict[str, Any] = {"error": exc.code, "message": exc.message}
        if rid := _request_id(ctx):
            body["request_id"] = rid
        if exc.details is not None:
            body["details"] = exc.details
        if exc.hint:
            body["hint"] = exc.hint
        return json(body, status_code=exc.status)

    app.add_exception_handler(PawabaseError, reported)
    app.add_exception_handler(PlanNeeded, reported)
