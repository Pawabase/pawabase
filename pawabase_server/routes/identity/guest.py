"""Guest sign-in: a session with no details that can be upgraded to a real account."""

from __future__ import annotations

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from pawabase_server.core.ids import new_ulid
from pawabase_server.core.ratelimit import rate_limit_middleware
from pawabase_server.identity import captcha, links
from pawabase_server.identity import emails as auth_emails
from pawabase_server.identity.accounts import (
    GUEST_DOMAIN,
    Accounts,
    create_account,
    find_by_email,
    is_guest,
    normalise_email,
    set_password,
    user_view,
)
from pawabase_server.identity.sessions import start_session
from pawabase_server.routes.identity.auth import config_for, signed_in_user


class Upgrade(BaseModel):
    email: str = Field(max_length=255)
    password: str | None = Field(default=None, min_length=1, max_length=1024)
    name: str | None = Field(default=None, max_length=200)
    redirect_to: str | None = None


def register(r: Router, accounts: Accounts) -> None:
    # A guest costs a row and a session, so starting them is limited harder than signing in.
    starts = rate_limit_middleware(
        {"limit": 10, "window": 60}, "akz:guest", accounts.settings.redis_url
    )
    limits = rate_limit_middleware(
        {"limit": 30, "window": 60}, "akz:guest-upgrade", accounts.settings.redis_url
    )

    @r.post(
        "/anonymous",
        middleware=[*starts, *captcha.guard(accounts, "anonymous")],
        summary="Start a guest session",
    )
    async def anonymous(ctx: HttpContext):
        config = await config_for(accounts, ctx)
        if not config.anonymous_enabled:
            raise HTTPException(status_code=403, detail="guest sign-in is disabled")
        user = await create_account(
            config,
            email=f"guest-{new_ulid().lower()}@{GUEST_DOMAIN}",
            password=None,
            app_metadata={"anonymous": True},
            max_users=accounts.max_users(config.env),
            enforce_restrictions=False,  # a guest has no address for a domain rule to judge
            grant_default_roles=False,
        )
        await accounts.emit(
            config.env,
            "user.created",
            {"user_id": str(user.id), "email": "", "method": "anonymous", "anonymous": True},
            actor=str(user.id),
        )
        return created(await start_session(accounts, config, user, method="anonymous", ctx=ctx))

    @r.post(
        "/anonymous/upgrade",
        request_model=Upgrade,
        middleware=limits,
        summary="Turn the signed-in guest into a real account",
    )
    async def upgrade(ctx: HttpContext, body: Upgrade):
        config = await config_for(accounts, ctx)
        user, _ = await signed_in_user(ctx)
        if not is_guest(user):
            raise HTTPException(status_code=409, detail="this is already a full account")
        if body.redirect_to and not config.redirect_allowed(body.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        email = normalise_email(body.email)
        if refusal := config.email_refused(email):
            raise HTTPException(status_code=403, detail=refusal)
        if await find_by_email(config.env, email):
            raise HTTPException(status_code=409, detail="an account with this email already exists")
        user.email = email
        user.email_verified_at = None
        if body.name:
            user.name = body.name
        update = ["email", "email_verified_at", "name", "app_metadata"]
        if body.password:
            await set_password(config, user, body.password)
            update += ["password", "password_changed_at"]
        user.app_metadata = {k: v for k, v in (user.app_metadata or {}).items() if k != "anonymous"}
        await user.save(update_fields=update)
        await accounts.emit(
            config.env,
            "user.upgraded",
            {"user_id": str(user.id), "email": email},
            actor=str(user.id),
        )
        token = await links.issue(accounts, config, "verify", user=user)
        await auth_emails.send(
            accounts,
            config,
            "verify",
            email,
            link=links.link(config, "verify", token, body.redirect_to),
        )
        return {"user": await user_view(user), "verification_sent": True}
