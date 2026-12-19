"""Guest sign-in: a session with no details that can be upgraded to a real account."""

from __future__ import annotations

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from kessi.container import kessi_of, route_limit
from kessi.control.gate.deps import config_for, signed_in_user
from kessi.identity.accounts.service import (
    GUEST_DOMAIN,
    create_account,
    find_by_email,
    is_guest,
    normalise_email,
    set_password,
    user_view,
)
from kessi.identity.emails import service as auth_emails
from kessi.identity.links import service as links
from kessi.identity.sessions.service import start_session
from kessi.platform.ids import new_ulid
from kessi.security.captcha import service as captcha


class Upgrade(BaseModel):
    email: str = Field(max_length=255)
    password: str | None = Field(default=None, min_length=1, max_length=1024)
    name: str | None = Field(default=None, max_length=200)
    redirect_to: str | None = None


def register(r: Router) -> None:
    # A guest costs a row and a session, so starting them is limited harder than signing in.
    starts = [route_limit("akz:guest", 10, 60)]
    limits = [route_limit("akz:guest-upgrade", 30, 60)]

    @r.post(
        "/anonymous",
        middleware=[*starts, *captcha.guard("anonymous")],
        summary="Start a guest session",
    )
    async def anonymous(ctx: HttpContext):
        config = await config_for(ctx)
        if not config.anonymous_enabled:
            raise HTTPException(status_code=403, detail="guest sign-in is disabled")
        user = await create_account(
            kessi_of(ctx),
            config,
            email=f"guest-{new_ulid().lower()}@{GUEST_DOMAIN}",
            password=None,
            app_metadata={"anonymous": True},
            enforce_restrictions=False,  # a guest has no address for a domain rule to judge
            grant_default_roles=False,
        )
        await kessi_of(ctx).emit(
            config.env,
            "user.created",
            {"user_id": str(user.id), "email": "", "method": "anonymous", "anonymous": True},
            actor=str(user.id),
        )
        return created(await start_session(kessi_of(ctx), config, user, method="anonymous", ctx=ctx))

    @r.post(
        "/anonymous/upgrade",
        request_model=Upgrade,
        middleware=limits,
        summary="Turn the signed-in guest into a real account",
    )
    async def upgrade(ctx: HttpContext, payload: Upgrade):
        config = await config_for(ctx)
        user, _ = await signed_in_user(ctx)
        if not is_guest(user):
            raise HTTPException(status_code=409, detail="this is already a full account")
        if payload.redirect_to and not config.redirect_allowed(payload.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        email = normalise_email(payload.email)
        if refusal := config.email_refused(email):
            raise HTTPException(status_code=403, detail=refusal)
        if await find_by_email(config.env, email):
            raise HTTPException(status_code=409, detail="an account with this email already exists")
        user.email = email
        user.email_verified_at = None
        if payload.name:
            user.name = payload.name
        update = ["email", "email_verified_at", "name", "app_metadata"]
        if payload.password:
            await set_password(kessi_of(ctx), config, user, payload.password)
            update += ["password", "password_changed_at"]
        user.app_metadata = {k: v for k, v in (user.app_metadata or {}).items() if k != "anonymous"}
        await user.save(update_fields=update)
        await kessi_of(ctx).emit(
            config.env,
            "user.upgraded",
            {"user_id": str(user.id), "email": email},
            actor=str(user.id),
        )
        token = await links.issue(kessi_of(ctx), config, "verify", user=user)
        await auth_emails.send(
            kessi_of(ctx),
            config,
            "verify",
            email,
            link=links.link(config, "verify", token, payload.redirect_to),
        )
        return {"user": await user_view(user), "verification_sent": True}
