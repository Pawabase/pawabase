"""``/mail/v1``: what the instance's services send mail through, and where Sendly reports what became of it."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from gatekit import PawabaseError, require_service
from jinja2 import TemplateError
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, SilloApp, created
from sillo.exceptions import HTTPException

from nesto.container import nesto_of
from nesto.delivery.common import signed_body
from nesto.delivery.mail import sendly_events
from nesto.delivery.mail.models import MailTemplate
from nesto.delivery.mail.routes import Attachment, _attachments
from nesto.delivery.state import load


class ServiceSend(BaseModel):
    #: The environment it is sent for; the key's own when left out.
    env: str | None = None
    to: str | list[str]
    cc: list[str] = Field(default_factory=list)
    bcc: list[str] = Field(default_factory=list)
    subject: str | None = None
    text: str | None = None
    html: str | None = None
    template: str | None = None
    data: dict[str, Any] | None = None
    #: Who sends it (``auth``, ``flow:welcome``, …), shown in the log.
    source: str = "api"
    from_email: str | None = None
    reply_to: str | None = None
    attachments: list[Attachment] = Field(default_factory=list)
    scheduled_at: datetime | None = None


async def delivered(ctx: HttpContext, secret: str, env: str | None) -> dict[str, Any]:
    """A Sendly event: delivered, bounced, complained. Signed with the account's webhook secret; applied once to the mail it names."""
    if not secret:
        raise HTTPException(status_code=404, detail="Not found")
    raw, headers = await signed_body(ctx)
    if not sendly_events.verified(secret, raw, headers):
        raise HTTPException(status_code=401, detail="invalid signature")
    try:
        event = json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="the body is not JSON") from exc
    if not isinstance(event, dict):
        raise HTTPException(status_code=400, detail="the body is not an event")
    return {"received": True, **await sendly_events.apply(event, env=env)}


async def platform_hook(ctx: HttpContext) -> dict[str, Any]:
    return await delivered(ctx, nesto_of(ctx).settings.sendly_webhook_secret, None)


async def environment_hook(ctx: HttpContext, env: str) -> dict[str, Any]:
    """The environment's own Sendly account, signed with that environment's secret."""
    n = nesto_of(ctx)
    return await delivered(ctx, n.mail.sendly_account(await load(n, env)).get("webhook_secret", ""), env)


def mount(app: SilloApp) -> None:
    r = Router(prefix="/mail/v1", tags=["mail"])

    @r.post("/send", request_model=ServiceSend, summary="Queue a message (secret key)")
    async def send(ctx: HttpContext, payload: ServiceSend):
        context = require_service(ctx)
        env = payload.env or context.env
        if not context.reaches(env):
            raise PawabaseError(f"This key does not reach the environment {env!r}.", status=403, code="forbidden")
        n = nesto_of(ctx)
        at = payload.scheduled_at
        try:
            row = await n.mail.enqueue(
                await load(n, env),
                [payload.to] if isinstance(payload.to, str) else payload.to,
                payload.subject or "",
                text=payload.text,
                html=payload.html,
                template=payload.template,
                data=payload.data,
                source=payload.source[:32],
                from_email=payload.from_email,
                reply_to=payload.reply_to,
                cc=payload.cc,
                bcc=payload.bcc,
                attachments=_attachments(payload.attachments),
                scheduled_at=at.replace(tzinfo=UTC) if at is not None and at.tzinfo is None else at,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'\"")) from exc
        except TemplateError as exc:
            raise HTTPException(status_code=422, detail=f"template: {exc}") from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return created({"id": row.id, "status": row.status})

    @r.get("/templates/{name}", summary="A template's published version (secret key)")
    async def template(ctx: HttpContext, name: str):
        row = await MailTemplate.get_or_none(env=require_service(ctx).env, name=name)
        if row is None:
            raise HTTPException(status_code=404, detail=f"no mail template {name!r}")
        return {"name": row.name, "status": row.status, "subject": row.subject, "html": row.html, "text": row.text}

    @r.post("/hooks/sendly", summary="Receive delivery events from Pawabase's own Sendly account")
    async def sendly(ctx: HttpContext):
        return await platform_hook(ctx)

    @r.post("/hooks/{env}/sendly", summary="Receive delivery events from an environment's own Sendly account")
    async def own_sendly(ctx: HttpContext, env: str):
        return await environment_hook(ctx, env)

    app.mount_router(r)
