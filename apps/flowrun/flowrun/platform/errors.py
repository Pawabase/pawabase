"""Failures flowrun reports on purpose."""

from __future__ import annotations

from typing import Any

from gatekit import PawabaseError

NOUNS = {
    "max_webhooks": "webhooks",
    "max_inbound_hooks": "inbound hooks",
    "max_scheduled_jobs": "schedules",
    "max_flow_runs_per_month": "flow runs this month",
    "max_queued_jobs": "jobs waiting to run",
}
ONE = {"max_webhooks": "webhook", "max_inbound_hooks": "inbound hook", "max_scheduled_jobs": "schedule"}


class QuotaExceeded(PawabaseError):
    """The project's plan does not allow this."""

    status = 403
    code = "quota_exceeded"

    def __init__(self, limit: str, allowed: int, used: int) -> None:
        noun = ONE[limit] if allowed == 1 and limit in ONE else NOUNS.get(limit, limit)
        super().__init__(
            f"This project's plan allows {allowed:,} {noun}; it has {used:,}.",
            hint="Remove some, or move the project to a larger plan.",
            details={"limit": limit, "allowed": allowed, "used": used},
        )


class FlowError(Exception):
    """A run failed, or a flow chose to fail (``error.raise``).

    Attributes:
        status: HTTP status to answer with when the flow serves a request.
        code: A stable machine-readable code.
        node: Where it happened.
    """

    def __init__(self, message: str, *, status: int = 500, code: str = "flow_error", node: str | None = None, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.node = node
        self.details = details


class ServiceError(FlowError):
    """Another service of the instance refused a call or could not be reached.

    ``upstream`` is the status it answered with (0: no answer), whatever ``status`` a flow then reports.
    """

    def __init__(self, service: str, message: str, *, upstream: int = 0, status: int = 500, code: str = "block_failed") -> None:
        super().__init__(message, status=status, code=code)
        self.service = service
        self.upstream = upstream


def error_body(code: str, message: str, details: Any = None) -> dict[str, Any]:
    body = {"error": code, "message": message}
    if details is not None:
        body["details"] = details
    return body


def install(app: Any) -> None:
    """Anything unexpected becomes one log line and ``{"error": "internal_error"}`` with a request id, never a traceback."""
    import logging

    from gatekit import Unavailable, install_errors, note
    from gatekit.failures import report
    from sillo import HttpContext, json

    logger = logging.getLogger("flowrun.errors")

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
        logger.warning("idhub could not be reached: %s", exc)
        return json({"error": "service_unavailable", "message": "Try again shortly."}, status_code=503)

    async def flow_error(ctx: HttpContext, exc: FlowError):
        status = exc.status if 400 <= exc.status < 600 else 500
        details = exc.details if isinstance(exc.details, (dict, list)) else None
        return json(error_body(exc.code, exc.message, details), status_code=status)

    install_errors(app)
    app.add_exception_handler(Unavailable, unavailable)
    app.add_exception_handler(FlowError, flow_error)
    app.add_exception_handler(Exception, failed)
    app.server_error_handler = failed
