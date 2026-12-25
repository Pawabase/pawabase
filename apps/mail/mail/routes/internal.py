"""``/internal/v1/mail``: what control asks, to show mail beside the rest of the project and to forget a person. A secret key, never public."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from gatekit import require_service
from pydantic import BaseModel
from sillo import HttpContext, Router, SilloApp
from sillo.exceptions import HTTPException
from tortoise.functions import Count

from mail.common import dump
from mail.models import MailLog
from mail.privacy import erase_address

#: What a list says of a message: never what it said.
COLUMNS = ("id", "to", "subject", "template", "status", "error", "source", "attempts", "created_at", "updated_at")
WAITING = ("queued", "sending")
MOST = 20_000


class EraseBody(BaseModel):
    email: str


def _since(ctx: HttpContext) -> datetime | None:
    text = ctx.query_params.get("since")
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="since is an ISO time") from exc
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def mount(app: SilloApp) -> None:
    r = Router(prefix="/internal/v1/mail", tags=["internal"])

    @r.get("/summary", summary="How many messages, by what became of them, and what is waiting")
    async def summary(ctx: HttpContext):
        require_service(ctx)
        since = _since(ctx)
        rows = MailLog.filter(created_at__gte=since) if since else MailLog.all()
        counts = {row["status"]: row["n"] for row in await rows.annotate(n=Count("id")).order_by().group_by("status").values("status", "n")}
        held = await MailLog.filter(status__in=WAITING).order_by("created_at").first().only("id", "created_at")
        return {
            "total": sum(counts.values()),
            "by_status": counts,
            "waiting": await MailLog.filter(status__in=WAITING).count(),
            "oldest_waiting": held.created_at.isoformat() if held else None,
        }

    @r.get("/messages", summary="Messages, newest first, without what they said")
    async def messages(ctx: HttpContext):
        """``since``, ``status`` (several with commas), ``q`` (in the error) and ``limit``. ``total`` counts every match."""
        require_service(ctx)
        params = ctx.query_params
        rows = MailLog.all()
        if since := _since(ctx):
            rows = rows.filter(created_at__gte=since)
        if statuses := [value for value in (params.get("status") or "").split(",") if value]:
            rows = rows.filter(status__in=statuses)
        total = await rows.count()
        if params.get("q"):
            rows = rows.filter(error__icontains=params["q"])
        try:
            limit = max(0, min(int(params.get("limit") or 100), MOST))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="limit is a number") from exc
        return {"total": total, "data": await rows.order_by("-id").limit(limit).values(*COLUMNS) if limit else []}

    @r.get("/messages/{id}", summary="One message, without what it said")
    async def message(ctx: HttpContext, id: str) -> dict[str, Any]:
        require_service(ctx)
        row = await MailLog.get_or_none(id=id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such message")
        return {name: value for name, value in dump(row).items() if name in (*COLUMNS, "provider_response")}

    @r.post("/erase", request_model=EraseBody, summary="Forget a person in the mail log")
    async def erase(ctx: HttpContext, payload: EraseBody):
        require_service(ctx)
        return {"emails": await erase_address(payload.email)}

    app.mount_router(r)
