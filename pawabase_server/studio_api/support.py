"""What the Studio API's route modules share: small helpers for reading requests and reporting failures."""

from __future__ import annotations

import json
from typing import Any

from sillo import HttpContext
from sillo.responses import JSONResponse

from pawabase_server.core.clients import ServiceError

MAX_JSON_BODY = 25 * 1024 * 1024


def detail_of(exc: ServiceError) -> str:
    return str(exc.body.get("detail") if isinstance(exc.body, dict) else exc.body)


def error_response(exc: ServiceError) -> JSONResponse:
    """A service's error, as the browser should see it: the service's own body and status."""
    body = exc.body if isinstance(exc.body, dict) else {"detail": exc.body}
    return JSONResponse(body, status_code=exc.status)


def failure_response(exc: BaseException, service: str) -> JSONResponse:
    """A failure that is not a clean error from the service: a timeout is a 504, anything else that went wrong on the way is a 502."""
    name = type(exc).__name__
    status = 504 if "Timeout" in name else 502
    what = "did not answer in time" if status == 504 else "could not be reached"
    return JSONResponse({"detail": f"the {service} service {what}"}, status_code=status)


async def json_body(ctx: HttpContext) -> dict[str, Any]:
    """A request's body as a mapping: JSON, or a form. Anything unreadable is an empty mapping, never an exception."""
    content_type = ctx.headers.get("content-type", "")
    if "application/json" in content_type:
        raw = await ctx.body
        if len(raw or b"") > MAX_JSON_BODY:
            return {}
        try:
            data = json.loads(raw or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}
    form = await ctx.form()
    return {k: form.get(k) for k in form}
