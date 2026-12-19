"""Mail in Studio: setup, sent mail, composing, previews, templates and their publishing, and the shared brand kit."""

from __future__ import annotations

import base64
import copy
import logging
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import httpx
from gatekit import manage
from jinja2 import TemplateError, TemplateSyntaxError
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from nesto.container import Nesto, nesto_of
from nesto.delivery.common import NAME_PATTERN, audit, changed, dump, page_params
from nesto.delivery.mail.models import (
    MailKit,
    MailLog,
    MailTemplate,
    MailTemplateVersion,
)
from nesto.delivery.mail.provider import provider_view, remove_provider, save_provider
from nesto.delivery.mail.service import MailManager, _jinja
from nesto.delivery.state import load

logger = logging.getLogger("nesto.mail")

#: The heavy columns a list of sent mail leaves out; one message's detail includes them.
HEAVY = ("html", "text", "attachments", "data")
#: The queue's own bookkeeping, which no view shows.
QUEUE = ("max_attempts", "next_attempt_at", "claimed_until")
#: Attachments a message may carry, in total, before base64.
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024


class Attachment(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = ""
    #: base64 of the file's bytes.
    content: str


class SendBody(BaseModel):
    to: list[str] = Field(min_length=1)
    cc: list[str] = Field(default_factory=list)
    bcc: list[str] = Field(default_factory=list)
    subject: str = ""
    html: str | None = None
    text: str | None = None
    template: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    from_email: str | None = None
    reply_to: str | None = None
    attachments: list[Attachment] = Field(default_factory=list)
    #: ISO time to send at; omitted (or in the past) sends now.
    scheduled_at: datetime | None = None


class MailTestBody(BaseModel):
    to: list[str]
    subject: str = "Pawabase test message"
    text: str = "This is a test message sent from Pawabase Studio."
    html: str | None = None
    template: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    from_email: str | None = None


class MailTemplateBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    subject: str = ""
    preheader: str = Field(default="", max_length=255)
    html: str = ""
    text: str = ""
    #: The visual editor's document for the published version; ``None`` for templates written as HTML.
    design: Any = None
    #: Unpublished edits: ``{subject, preheader, html, text, design, saved_at}``.
    draft: dict[str, Any] | None = None
    status: Literal["draft", "published", "archived"] = "published"
    category: str = Field(default="", max_length=32)
    tags: list[str] = Field(default_factory=list)
    folder: str = Field(default="", max_length=64)
    favorite: bool = False
    #: ``[{name, description, sample}]``: the values the template reads.
    variables: list[dict[str, Any]] = Field(default_factory=list)


class RenderBody(BaseModel):
    subject: str = ""
    html: str = ""
    text: str = ""
    data: dict[str, Any] = Field(default_factory=dict)


class ConnectionBody(BaseModel):
    #: ``smtp`` (the default) connects to a mail server; ``sendly`` asks Sendly whether an API key works and which domains it sends from.
    provider: str = Field(default="smtp", pattern="^(smtp|sendly)$")
    host: str = ""
    api_key: str | None = None
    #: A saved Sendly key: the name of the secret holding it.
    api_key_secret: str | None = None
    port: int = 587
    username: str | None = None
    password: str | None = None
    #: A saved provider's password: the name of the secret holding it.
    password_secret: str | None = None
    use_ssl: bool | None = None
    use_tls: bool | None = None


class ProviderBody(BaseModel):
    """An SMTP server, or ``kind: sendly`` with a key. Any value may be a ``secret://NAME`` reference."""

    model_config = {"populate_by_name": True}

    kind: Literal["smtp", "sendly"] | None = None
    host: str | None = None
    port: int | None = Field(default=None, ge=1, le=65535)
    username: str | None = None
    password: str | None = None
    api_key: str | None = None
    webhook_secret: str | None = None
    sender: str | None = Field(default=None, alias="from")
    reply_to: str | None = None
    use_ssl: bool | None = None
    use_tls: bool | None = None
    suppress: bool | None = None


class PublishBody(BaseModel):
    note: str = Field(default="", max_length=255)


class RenameBody(BaseModel):
    to: str = Field(pattern=NAME_PATTERN)


class KitBody(BaseModel):
    brand: dict[str, Any] = Field(default_factory=dict)
    palettes: list[dict[str, Any]] = Field(default_factory=list)
    blocks: list[dict[str, Any]] = Field(default_factory=list)
    folders: list[str] = Field(default_factory=list)


def _summary(row: MailLog) -> dict[str, Any]:
    data = dump(row, exclude=(*HEAVY, *QUEUE))
    data["attachments"] = [
        {
            "filename": a.get("filename"),
            "content_type": a.get("content_type"),
            "size": a.get("size"),
        }
        for a in row.attachments or []
    ]
    return data


def _mentions(value: Any, name: str) -> bool:
    """Whether a flow definition sends the template *name* (a node whose ``template`` is it)."""
    if isinstance(value, dict):
        if value.get("template") == name:
            return True
        return any(_mentions(item, name) for item in value.values())
    if isinstance(value, list):
        return any(_mentions(item, name) for item in value)
    return False


def _attachments(items: list[Attachment]) -> list[dict[str, Any]]:
    total = 0
    out = []
    for item in items:
        try:
            raw = base64.b64decode(item.content, validate=True)
        except ValueError as exc:
            raise HTTPException(
                status_code=422, detail=f"attachment {item.filename!r} is not base64"
            ) from exc
        total += len(raw)
        out.append(
            {
                "filename": item.filename,
                "content_type": item.content_type or "application/octet-stream",
                "size": len(raw),
                "content": item.content,
            }
        )
    if total > MAX_ATTACHMENT_BYTES:
        raise HTTPException(status_code=413, detail="attachments may total at most 10 MB")
    return out


def mail_of(ctx: HttpContext) -> MailManager:
    return nesto_of(ctx).mail


def checked(body: MailTemplateBody) -> dict[str, Any]:
    """The template's fields, once every part of it and of its draft is a template Jinja can read."""
    draft = body.draft or {}
    for label in ("subject", "preheader", "html", "text"):
        for where, source in (("", getattr(body, label)), ("draft ", draft.get(label) or "")):
            try:
                _jinja.parse(source)
            except TemplateSyntaxError as exc:
                raise HTTPException(status_code=422, detail=f"{where}{label}: {exc}") from exc
    return body.model_dump()


async def flows_of(n: Nesto, env: str) -> list[dict[str, Any]]:
    """The environment's flows, from hustl. Only to say which ones send a template, so hustl being away is no failure."""
    try:
        response = await n.call("hustl", "GET", f"/platform/v1/envs/{env}/flows", env=env)
        response.raise_for_status()
        return response.json().get("data") or []
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("could not read the flows of %s: %s", env, exc)
        return []


def register(r: Router) -> None:
    base = "/envs/{env}"

    # ── setup ────────────────────────────────────────────────────────────

    @r.get(
        f"{base}/mail/config",
        tags=["mail"],
        summary="The mail setup this environment has, and which variable each part comes from",
    )
    async def mail_config(ctx: HttpContext, env: str):
        manage(ctx, env)
        return mail_of(ctx).describe(await load(nesto_of(ctx), env))

    @r.post(
        f"{base}/mail/connection",
        tags=["mail"],
        request_model=ConnectionBody,
        summary="Connect and sign in to an SMTP server, or check a Sendly key, without sending",
    )
    async def mail_connection(ctx: HttpContext, env: str, payload: ConnectionBody):
        manage(ctx, env)
        if payload.provider == "sendly":
            return await mail_of(ctx).test_sendly(
                await load(nesto_of(ctx), env), payload.model_dump(exclude_none=True)
            )
        if not payload.host.strip():
            raise HTTPException(status_code=422, detail="a host is required")
        try:
            return await mail_of(ctx).test_connection(
                await load(nesto_of(ctx), env), payload.model_dump(exclude_none=True)
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    @r.get(f"{base}/mail/provider", tags=["mail"], summary="The provider saved for this environment; secrets are masked")
    async def get_provider(ctx: HttpContext, env: str):
        manage(ctx, env)
        return {"provider": provider_view(await load(nesto_of(ctx), env))}

    @r.put(
        f"{base}/mail/provider",
        tags=["mail"],
        request_model=ProviderBody,
        summary="Save the environment's own mail provider (SMTP or Sendly)",
    )
    async def put_provider(ctx: HttpContext, env: str, payload: ProviderBody):
        manage(ctx, env)
        n = nesto_of(ctx)
        await save_provider(n, env, payload.model_dump(by_alias=True, exclude_none=True))
        await changed(ctx, env, "mail.provider.updated", env)
        return {"provider": provider_view(await load(n, env))}

    @r.delete(f"{base}/mail/provider", tags=["mail"], summary="Go back to the instance's own sender")
    async def delete_provider(ctx: HttpContext, env: str):
        manage(ctx, env)
        await remove_provider(nesto_of(ctx), env)
        await changed(ctx, env, "mail.provider.removed", env)
        return no_content()

    # ── sent mail ────────────────────────────────────────────────────────

    @r.get(
        f"{base}/mail/log",
        tags=["mail"],
        summary="Messages sent, scheduled or suppressed",
    )
    async def mail_log(ctx: HttpContext, env: str):
        manage(ctx, env)
        limit, offset = page_params(ctx, default=100)
        query = MailLog.filter(env=env)
        params = ctx.query_params
        if params.get("status") and params["status"] != "all":
            query = query.filter(status=params["status"])
        if params.get("template"):
            query = query.filter(template=params["template"])
        if params.get("q"):
            needle = params["q"]
            # Recipients are a JSON list: search its text form along with the subject.
            rows = await query.order_by("-id").limit(2000)
            needle_lower = needle.lower()
            rows = [
                row
                for row in rows
                if needle_lower in (row.subject or "").lower()
                or any(needle_lower in str(addr).lower() for addr in row.to or [])
            ]
            return {"data": [_summary(row) for row in rows[offset : offset + limit]]}
        rows = await query.order_by("-id").offset(offset).limit(limit)
        return {"data": [_summary(row) for row in rows]}

    @r.get(
        f"{base}/mail/log/{{id}}",
        tags=["mail"],
        summary="One message, with what it carried",
    )
    async def mail_message(ctx: HttpContext, env: str, id: str):
        manage(ctx, env)
        row = await MailLog.get_or_none(env=env, id=id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such message")
        data = dump(row, exclude=QUEUE)
        data["attachments"] = [
            {k: v for k, v in a.items() if k != "content"} for a in row.attachments or []
        ]
        data["retries"] = [
            _summary(r) for r in await MailLog.filter(env=env, retry_of=row.id).order_by("id")
        ]
        return data

    @r.post(
        f"{base}/mail/log/{{id}}/retry",
        tags=["mail"],
        summary="Send a logged message again",
    )
    async def mail_retry(ctx: HttpContext, env: str, id: str):
        manage(ctx, env)
        row = await MailLog.get_or_none(env=env, id=id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such message")
        if row.html is None and row.text is None:
            raise HTTPException(
                status_code=409,
                detail="this message was logged before Studio kept message content, so it cannot be resent",
            )
        try:
            return await mail_of(ctx).retry(await load(nesto_of(ctx), env), row)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {exc}") from exc

    @r.post(
        f"{base}/mail/log/{{id}}/cancel",
        tags=["mail"],
        summary="Cancel a scheduled message",
    )
    async def mail_cancel(ctx: HttpContext, env: str, id: str):
        manage(ctx, env)
        if not await MailLog.filter(env=env, id=id, status__in=("scheduled", "queued")).update(status="canceled"):
            raise HTTPException(
                status_code=409, detail="only a message still waiting to be sent can be canceled"
            )
        return {"canceled": True}

    @r.get(
        f"{base}/mail/stats",
        tags=["mail"],
        summary="Totals, a daily series and recent errors",
    )
    async def mail_stats(ctx: HttpContext, env: str):
        manage(ctx, env)
        try:
            days = max(1, min(int(ctx.query_params.get("days", 30)), 365))
        except ValueError:
            days = 30
        since = datetime.now(UTC) - timedelta(days=days)
        rows = await MailLog.filter(env=env, created_at__gte=since).only(
            "id", "status", "template", "created_at", "error", "subject", "to"
        )
        totals = Counter(row.status for row in rows)
        series: dict[str, Counter] = {}
        for offset in range(days - 1, -1, -1):
            series[(datetime.now(UTC) - timedelta(days=offset)).date().isoformat()] = Counter()
        for row in rows:
            key = row.created_at.date().isoformat()
            if key in series:
                series[key][row.status] += 1
        templates = Counter(row.template for row in rows if row.template)
        errors = sorted(
            (row for row in rows if row.status == "failed"), key=lambda row: row.id, reverse=True
        )[:8]
        return {
            "days": days,
            "total": len(rows),
            "by_status": dict(totals),
            "series": [
                {
                    "day": day,
                    "sent": c["sent"],
                    "failed": c["failed"],
                    "suppressed": c["suppressed"],
                }
                for day, c in series.items()
            ],
            "top_templates": [
                {"template": name, "count": count} for name, count in templates.most_common(6)
            ],
            "errors": [
                {
                    "id": row.id,
                    "subject": row.subject,
                    "to": row.to,
                    "error": row.error,
                    "created_at": row.created_at,
                }
                for row in errors
            ],
            "scheduled": await MailLog.filter(env=env, status="scheduled").count(),
        }

    # ── sending ──────────────────────────────────────────────────────────

    async def _send(ctx: HttpContext, env: str, body: SendBody | MailTestBody, source: str, **extra):
        state = await load(nesto_of(ctx), env)
        try:
            return await mail_of(ctx).send(
                state,
                body.to,
                body.subject,
                text=body.text,
                html=body.html,
                template=body.template,
                data=body.data,
                source=source,
                from_email=body.from_email,
                **extra,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc).strip("'\"")) from exc
        except TemplateError as exc:
            raise HTTPException(status_code=422, detail=f"template: {exc}") from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {exc}") from exc

    @r.post(
        f"{base}/mail/test",
        tags=["mail"],
        request_model=MailTestBody,
        summary="Send a message now",
    )
    async def mail_test(ctx: HttpContext, env: str, payload: MailTestBody):
        manage(ctx, env)
        return await _send(ctx, env, payload, "studio")

    @r.post(
        f"{base}/mail/send",
        tags=["mail"],
        request_model=SendBody,
        summary="Compose and send a message, now or at a set time",
    )
    async def mail_send(ctx: HttpContext, env: str, payload: SendBody):
        manage(ctx, env)
        scheduled = payload.scheduled_at
        if scheduled is not None and scheduled.tzinfo is None:
            scheduled = scheduled.replace(tzinfo=UTC)
        return await _send(
            ctx,
            env,
            payload,
            "composer",
            reply_to=payload.reply_to,
            cc=payload.cc,
            bcc=payload.bcc,
            attachments=_attachments(payload.attachments),
            scheduled_at=scheduled,
        )

    @r.post(
        f"{base}/mail/render",
        tags=["mail"],
        request_model=RenderBody,
        summary="Render a subject and bodies with sample data, as sending would",
    )
    async def mail_render(ctx: HttpContext, env: str, payload: RenderBody):
        manage(ctx, env)
        try:
            subject, html, text = mail_of(ctx).render_source(
                payload.subject, payload.html, payload.text, payload.data
            )
        except TemplateError as exc:
            raise HTTPException(status_code=422, detail=f"{type(exc).__name__}: {exc}") from exc
        return {"subject": subject, "html": html or "", "text": text or ""}

    # ── templates ────────────────────────────────────────────────────────

    @r.get(f"{base}/mail-templates", tags=["mail templates"], name="mail-templates.list", summary="List mail templates")
    async def list_templates(ctx: HttpContext, env: str):
        manage(ctx, env)
        return {"data": [dump(item) for item in await MailTemplate.filter(env=env)]}

    @r.post(
        f"{base}/mail-templates",
        tags=["mail templates"],
        name="mail-templates.create",
        request_model=MailTemplateBody,
        summary="Create mail template",
    )
    async def create_template(ctx: HttpContext, env: str, payload: MailTemplateBody):
        manage(ctx, env)
        data = checked(payload)
        if await MailTemplate.filter(env=env, name=payload.name).exists():
            raise HTTPException(status_code=409, detail="mail-template already exists")
        item = await MailTemplate.create(env=env, **data)
        await changed(ctx, env, "mail-templates.created", item.name)
        return created(dump(item))

    async def _definition(ctx: HttpContext, env: str, key: str) -> MailTemplate:
        manage(ctx, env)
        item = await MailTemplate.get_or_none(env=env, name=key)
        if item is None:
            raise HTTPException(status_code=404, detail=f"no mail-template {key!r}")
        return item

    @r.get(f"{base}/mail-templates/{{key}}", tags=["mail templates"], name="mail-templates.get", summary="Get mail template")
    async def get_template(ctx: HttpContext, env: str, key: str):
        return dump(await _definition(ctx, env, key))

    @r.put(
        f"{base}/mail-templates/{{key}}",
        tags=["mail templates"],
        name="mail-templates.replace",
        request_model=MailTemplateBody,
        summary="Replace mail template",
    )
    async def replace_template(ctx: HttpContext, env: str, key: str, payload: MailTemplateBody):
        item = await _definition(ctx, env, key)
        for field, value in checked(payload).items():
            setattr(item, field, value)
        await item.save()
        await changed(ctx, env, "mail-templates.updated", key)
        return dump(item)

    @r.delete(f"{base}/mail-templates/{{key}}", tags=["mail templates"], name="mail-templates.delete", summary="Delete mail template")
    async def delete_template(ctx: HttpContext, env: str, key: str):
        item = await _definition(ctx, env, key)
        await item.delete()
        await changed(ctx, env, "mail-templates.deleted", key)
        return no_content()

    # ── templates: publishing, versions, renaming, usage ────────────────

    async def _template(ctx: HttpContext, env: str, name: str) -> MailTemplate:
        manage(ctx, env)
        item = await MailTemplate.get_or_none(env=env, name=name)
        if item is None:
            raise HTTPException(status_code=404, detail=f"no mail template {name!r}")
        return item

    @r.post(
        f"{base}/mail-templates/{{name}}/publish",
        tags=["mail"],
        request_model=PublishBody,
        summary="Publish a template's draft as a new version",
    )
    async def publish(ctx: HttpContext, env: str, name: str, payload: PublishBody):
        item = await _template(ctx, env, name)
        draft = item.draft or {}
        if draft:
            for field in ("subject", "preheader", "html", "text", "design"):
                if field in draft:
                    setattr(item, field, draft[field])
        try:
            mail_of(ctx).render_source(item.subject, item.html, item.text, {})
        except TemplateError:
            pass  # undefined values are fine without data; syntax was checked when the draft was saved
        if not (item.html or item.text):
            raise HTTPException(
                status_code=422, detail="a template needs a body before it can be published"
            )
        last = await MailTemplateVersion.filter(env=env, template=name).order_by("-number").first()
        number = (last.number if last else 0) + 1
        await MailTemplateVersion.create(
            env=env,
            template=name,
            number=number,
            subject=item.subject,
            preheader=item.preheader,
            html=item.html,
            text=item.text,
            design=copy.deepcopy(item.design),
            note=payload.note,
        )
        item.draft = None
        item.status = "published"
        item.published_at = datetime.now(UTC)
        await item.save()
        await changed(ctx, env, "mail-templates.published", name, {"version": number})
        return {**dump(item), "version": number}

    @r.get(
        f"{base}/mail-templates/{{name}}/versions",
        tags=["mail"],
        summary="Published versions of a template, newest first",
    )
    async def versions(ctx: HttpContext, env: str, name: str):
        await _template(ctx, env, name)
        rows = await MailTemplateVersion.filter(env=env, template=name).order_by("-number")
        return {
            "data": [
                dump(row, exclude=("design",)) | {"has_design": row.design is not None}
                for row in rows
            ]
        }

    @r.get(
        f"{base}/mail-templates/{{name}}/versions/{{number}}",
        tags=["mail"],
        summary="One published version",
    )
    async def version(ctx: HttpContext, env: str, name: str, number: int):
        manage(ctx, env)
        row = await MailTemplateVersion.get_or_none(env=env, template=name, number=number)
        if row is None:
            raise HTTPException(status_code=404, detail="no such version")
        return dump(row)

    @r.post(
        f"{base}/mail-templates/{{name}}/versions/{{number}}/restore",
        tags=["mail"],
        summary="Put an older version back as the draft",
    )
    async def restore(ctx: HttpContext, env: str, name: str, number: int):
        item = await _template(ctx, env, name)
        row = await MailTemplateVersion.get_or_none(env=env, template=name, number=number)
        if row is None:
            raise HTTPException(status_code=404, detail="no such version")
        item.draft = {
            "subject": row.subject,
            "preheader": row.preheader,
            "html": row.html,
            "text": row.text,
            "design": copy.deepcopy(row.design),
            "saved_at": datetime.now(UTC).isoformat(),
            "restored_from": number,
        }
        await item.save()
        await changed(ctx, env, "mail-templates.restored", name, {"version": number})
        return dump(item)

    @r.post(
        f"{base}/mail-templates/{{name}}/rename",
        tags=["mail"],
        request_model=RenameBody,
        summary="Rename a template, keeping its versions",
    )
    async def rename(ctx: HttpContext, env: str, name: str, payload: RenameBody):
        item = await _template(ctx, env, name)
        if payload.to == name:
            return dump(item)
        if await MailTemplate.filter(env=env, name=payload.to).exists():
            raise HTTPException(
                status_code=409, detail=f"a template named {payload.to!r} already exists"
            )
        item.name = payload.to
        await item.save()
        await MailTemplateVersion.filter(env=env, template=name).update(template=payload.to)
        await changed(ctx, env, "mail-templates.renamed", payload.to, {"from": name})
        flows = [
            flow["name"]
            for flow in await flows_of(nesto_of(ctx), env)
            if _mentions(flow.get("definition"), name)
        ]
        return {**dump(item), "flows_to_update": flows}

    @r.get(
        f"{base}/mail/templates/usage",
        tags=["mail"],
        summary="How often each template was sent, and which flows send it",
    )
    async def usage(ctx: HttpContext, env: str):
        manage(ctx, env)
        templates = await MailTemplate.filter(env=env).only("id", "name")
        flows = await flows_of(nesto_of(ctx), env)
        since = datetime.now(UTC) - timedelta(days=30)
        rows = (
            await MailLog.filter(env=env, template__not_isnull=True)
            .only("id", "template", "status", "created_at")
            .order_by("-id")
            .limit(20000)
        )
        out: dict[str, dict[str, Any]] = {
            t.name: {"sent": 0, "failed": 0, "last_30_days": 0, "last_sent_at": None, "flows": []}
            for t in templates
        }
        for row in rows:
            entry = out.get(row.template)
            if entry is None:
                continue
            if row.status in ("sent", "suppressed"):
                entry["sent"] += 1
            elif row.status == "failed":
                entry["failed"] += 1
            if row.created_at >= since:
                entry["last_30_days"] += 1
            if entry["last_sent_at"] is None:
                entry["last_sent_at"] = row.created_at
        for flow in flows:
            for name, entry in out.items():
                if _mentions(flow.get("definition"), name):
                    entry["flows"].append(flow["name"])
        return {"data": out}

    # ── brand kit ────────────────────────────────────────────────────────

    @r.get(
        f"{base}/mail/kit",
        tags=["mail"],
        summary="Brand styles, palettes, reusable blocks and folders",
    )
    async def kit(ctx: HttpContext, env: str):
        manage(ctx, env)
        row = await MailKit.get_or_none(env=env)
        return (
            dump(row)
            if row
            else {"env": env, "brand": {}, "palettes": [], "blocks": [], "folders": []}
        )

    @r.put(
        f"{base}/mail/kit",
        tags=["mail"],
        request_model=KitBody,
        summary="Save brand styles, palettes, reusable blocks and folders",
    )
    async def save_kit(ctx: HttpContext, env: str, payload: KitBody):
        manage(ctx, env)
        row = await MailKit.get_or_none(env=env)
        if row is None:
            row = await MailKit.create(env=env, **payload.model_dump())
        else:
            for field, value in payload.model_dump().items():
                setattr(row, field, value)
            await row.save()
        await audit(ctx, "mail.kit.updated", env=env, target=env)
        return dump(row)
