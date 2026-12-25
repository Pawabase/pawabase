"""Sign-in mail's settings: the project's own credentials for Studio, and Pawabase's credentials and limits for the platform."""

from __future__ import annotations

from email.utils import parseaddr
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator
from sillo import HttpContext, Router, no_content
from sillo.exceptions import HTTPException

from idhub.container import idhub_of, route_limit
from idhub.control.gate.context import require_platform, require_service
from idhub.identity.emails.models import AuthMail
from idhub.identity.emails.service import DEFAULTS, NEEDS


class Credentials(BaseModel):
    """An SMTP server, or a Sendly account."""

    model_config = {"populate_by_name": True, "extra": "forbid"}

    kind: Literal["smtp", "sendly"] = "smtp"
    host: str = Field(default="", max_length=255)
    port: int = Field(default=587, ge=1, le=65535)
    username: str = Field(default="", max_length=320)
    password: str = Field(default="", max_length=2000)
    api_key: str = Field(default="", max_length=500)
    #: ``Acme <hello@acme.com>`` or just the address. Without a name, the project's is used.
    sender: str = Field(alias="from", max_length=400)
    reply_to: str = Field(default="", max_length=320)

    @field_validator("host", "username", "password", "api_key", "sender", "reply_to")
    @classmethod
    def one_line(cls, value: str) -> str:
        if any(ord(char) < 32 for char in value):
            raise ValueError("must be one line")
        return value.strip()

    @model_validator(mode="after")
    def complete(self) -> Credentials:
        for value in (self.sender, *([self.reply_to] if self.reply_to else [])):
            mailbox = parseaddr(value)[1]
            if not all(mailbox.rpartition("@")[::2]):
                raise ValueError(f"{value!r} is not an email address")
        if not (self.api_key if self.kind == "sendly" else self.host):
            raise ValueError("a Sendly account needs an api_key" if self.kind == "sendly" else "an SMTP server needs a host")
        return self

    def stored(self) -> dict[str, Any]:
        unused = {"host", "port", "username", "password"} if self.kind == "sendly" else {"api_key"}
        return self.model_dump(by_alias=True, exclude=unused)


class ThroughCloud(BaseModel):
    """Pawabase Cloud sends it. Only the platform may set this: the project's key goes to *url* with every message."""

    model_config = {"populate_by_name": True, "extra": "forbid"}

    kind: Literal["cloud"]
    url: str = Field(max_length=500, pattern=r"^https?://[^\s@]+$")
    #: The address Cloud sends from, to show. Cloud decides it, whatever this says.
    sender: str = Field(alias="from", max_length=400)

    def stored(self) -> dict[str, Any]:
        return self.model_dump(by_alias=True)


class Limits(BaseModel):
    """Leave one out (or null) for no limit. 0 lets nothing through."""

    model_config = {"extra": "forbid"}

    per_hour: int | None = Field(default=None, ge=0)
    per_month: int | None = Field(default=None, ge=0)


class PlatformMail(BaseModel):
    model_config = {"extra": "forbid"}

    #: What Pawabase's own mail goes out with. Left out, the stored ones stay; null removes them.
    credentials: ThroughCloud | Credentials | None = None
    #: Replaces both limits. Left out, they stay.
    limits: Limits | None = None


class TestMail(BaseModel):
    to: str = Field(max_length=320, pattern=r"^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$")


def _row(row: AuthMail) -> dict[str, Any]:
    return {
        "id": row.id, "kind": row.kind, "to": row.to, "subject": row.subject, "status": row.status, "via": row.via, "error": row.error,
        "attempts": row.attempts, "created_at": row.created_at.isoformat(), "sent_at": row.sent_at.isoformat() if row.sent_at else None,
    }  # fmt: skip


def register_admin(r: Router, *, prefix: str, tag: str, internal: bool) -> None:
    @r.get(f"{prefix}/mail", tags=[tag], summary="Who sends sign-in email, its limits and what is used of them")
    async def get_mail(ctx: HttpContext):
        require_service(ctx)
        return await idhub_of(ctx).mail.senders.view()

    @r.put(f"{prefix}/mail", tags=[tag], request_model=Credentials, summary="Send sign-in email with the project's own credentials")
    async def put_mail(ctx: HttpContext, payload: Credentials):
        require_service(ctx)
        senders = idhub_of(ctx).mail.senders
        await senders.save("own", payload.stored())
        return await senders.view()

    @r.delete(f"{prefix}/mail", tags=[tag], summary="Remove the project's own credentials and go back to Pawabase's")
    async def delete_mail(ctx: HttpContext):
        require_service(ctx)
        await idhub_of(ctx).mail.senders.save("own", None)
        return no_content()

    @r.post(
        f"{prefix}/mail/test", tags=[tag], request_model=TestMail, middleware=[route_limit("idhub:mail-test", 10, 60)], summary="Send a test email and say whether it went"
    )
    async def test_mail(ctx: HttpContext, payload: TestMail):
        require_service(ctx)
        k = idhub_of(ctx)
        row = await k.mail.test(payload.to, (await k.config()).project_name or "Pawabase")
        return {"ok": row.status == "sent", "error": row.error}

    @r.get(f"{prefix}/mail/messages", tags=[tag], summary="The sign-in emails, with Pawabase's wording and what each must contain")
    async def messages(ctx: HttpContext):
        require_service(ctx)
        return {"data": [{"kind": kind, **words, "needs": NEEDS.get(kind)} for kind, words in DEFAULTS.items()]}

    @r.get(f"{prefix}/mail/log", tags=[tag], summary="Sign-in emails of the last 30 days, newest first, without their text")
    async def mail_log(ctx: HttpContext):
        require_service(ctx)
        query = ctx.query_params
        try:
            limit = min(200, max(1, int(query.get("limit") or 50)))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="limit is a whole number") from exc
        rows = AuthMail.all().order_by("-created_at")
        if query.get("status"):
            rows = rows.filter(status__in=query["status"].split(","))
        if query.get("kind"):
            rows = rows.filter(kind=query["kind"])
        if query.get("q"):
            rows = rows.filter(to__icontains=query["q"].strip())
        found = await rows.limit(limit + 1)
        return {"data": [_row(row) for row in found[:limit]], "more": len(found) > limit}


def register_platform(r: Router) -> None:
    @r.get("/mail", tags=["settings"], summary="Who sends sign-in email, its limits and what is used of them")
    async def get_platform_mail(ctx: HttpContext):
        require_service(ctx)
        return await idhub_of(ctx).mail.senders.view()

    @r.put("/mail", tags=["settings"], request_model=PlatformMail, summary="Set Pawabase's mail credentials and limits (the platform's admin token only)")
    async def put_platform_mail(ctx: HttpContext, payload: PlatformMail):
        require_platform(ctx)
        senders = idhub_of(ctx).mail.senders
        given = payload.model_fields_set
        values = (payload.credentials.stored() if payload.credentials else None) if "credentials" in given else await senders.saved("pawabase")
        await senders.save("pawabase", values, **({"limits": payload.limits.model_dump() if payload.limits else {}} if "limits" in given else {}))
        return await senders.view()
