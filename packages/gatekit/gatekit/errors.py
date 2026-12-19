"""Failures reported on purpose: ``{"error", "message", "details"?, "hint"?, "request_id"?}``. Anything else keeps Sillo's bodies."""

from __future__ import annotations

from typing import Any

from sillo import HttpContext, SilloApp, json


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


def install_errors(app: SilloApp) -> None:
    async def reported(ctx: HttpContext, exc: PawabaseError):
        body: dict[str, Any] = {"error": exc.code, "message": exc.message}
        if rid := ctx.headers.get("x-request-id"):
            body["request_id"] = rid
        if exc.details is not None:
            body["details"] = exc.details
        if exc.hint:
            body["hint"] = exc.hint
        return json(body, status_code=exc.status)

    app.add_exception_handler(PawabaseError, reported)
