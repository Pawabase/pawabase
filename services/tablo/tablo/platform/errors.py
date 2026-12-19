"""Anything unexpected becomes one log line and ``{"error": "internal_error"}`` with a request id, never a traceback."""

from __future__ import annotations

import logging
from typing import Any

from gatekit import Unavailable, install_errors, note
from gatekit.failures import report
from sillo import HttpContext, SilloApp, json

logger = logging.getLogger("tablo.errors")


def install(app: SilloApp) -> None:
    async def failed(ctx: HttpContext, exc: Exception):
        failure = report(exc)
        rid = ctx.headers.get("x-request-id")
        logger.error("500 %s %s %s request=%s", ctx.method, ctx.url.path, failure.line(), rid)
        note("error", failure.summary)
        note("traceback", failure.trace())
        body: dict[str, Any] = {"error": "internal_error", "message": "Something went wrong on our side."}
        if rid:
            body["request_id"] = rid
        return json(body, status_code=500)

    async def unavailable(ctx: HttpContext, exc: Unavailable):
        logger.warning("kessi could not be reached: %s", exc)
        return json({"error": "service_unavailable", "message": "Try again shortly."}, status_code=503)

    install_errors(app)
    app.add_exception_handler(Unavailable, unavailable)
    app.add_exception_handler(Exception, failed)
    app.server_error_handler = failed
