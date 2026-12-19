"""``/ops/v1``: what the other services ask of the request log and the mail log. A secret key, in the environment the request names.

    GET  /ops/v1/requests?user=&limit=&since=&before=   ``{"total", "data"}``, newest first
    POST /ops/v1/privacy/erase {user_id, email}         ``{"requests", "emails"}``: how many rows stopped pointing at the person
    GET  /ops/v1/traces/failures | /traces/top | /traces/{ref}
"""

from __future__ import annotations

from datetime import UTC

from gatekit import require_service
from pydantic import BaseModel
from sillo import HttpContext, Router, SilloApp
from sillo.exceptions import HTTPException

from nesto.container import nesto_of
from nesto.delivery.mail.privacy import erase_address
from nesto.observe.common import aware, page_params
from nesto.observe.requests.models import RequestLog
from nesto.observe.traces import routes as trace_routes

COLUMNS = (
    "id", "request_id", "service", "method", "path", "route", "status", "duration_ms", "started_at", "role", "user", "ip", "country",
    "user_agent", "error", "bytes_in", "bytes_out",
)  # fmt: skip


class EraseBody(BaseModel):
    user_id: str = ""
    email: str | None = None


async def erase_requests(env: str, user_id: str) -> int:
    # The headers a request kept can carry the person's address (x-forwarded-for) and browser: they go with the rest of who it was.
    for row_id, notes in await RequestLog.filter(env=env, user=user_id).values_list("id", "notes"):
        if isinstance(notes, dict) and "http" in notes:
            await RequestLog.filter(id=row_id).update(notes={k: v for k, v in notes.items() if k != "http"})
    return await RequestLog.filter(env=env, user=user_id).update(user=None, ip=None, user_agent=None, country=None)


def mount(app: SilloApp) -> None:
    r = Router(prefix="/ops/v1", tags=["ops"])

    @r.get("/requests", summary="Requests a person made, newest first")
    async def requests(ctx: HttpContext):
        env = require_service(ctx).env
        await nesto_of(ctx).observe.requests.drain()
        limit, offset = page_params(ctx, maximum=5000)
        rows = RequestLog.filter(env=env)
        if ctx.query_params.get("user"):
            rows = rows.filter(user=ctx.query_params["user"])
        for name, lookup in (("since", "started_at__gte"), ("before", "started_at__lt")):
            if text := ctx.query_params.get(name):
                moment = aware(text)
                if moment is None:
                    raise HTTPException(status_code=400, detail=f"{name} must be an ISO time")
                rows = rows.filter(**{lookup: moment.astimezone(UTC).isoformat()})
        return {"total": await rows.count(), "data": await rows.order_by("-id").offset(offset).limit(limit).values(*COLUMNS)}

    @r.post("/privacy/erase", request_model=EraseBody, summary="Forget who a person was in the request log and the mail log")
    async def erase(ctx: HttpContext, payload: EraseBody):
        env = require_service(ctx).env
        await nesto_of(ctx).observe.requests.drain()
        return {
            "requests": await erase_requests(env, payload.user_id) if payload.user_id else 0,
            "emails": await erase_address(env, payload.email) if payload.email else 0,
        }

    trace_routes.register(r)
    app.mount_router(r)
