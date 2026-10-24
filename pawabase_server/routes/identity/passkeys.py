"""Passkey sign-in and the signed-in person's own passkeys."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from pawabase_server.core.ratelimit import rate_limit_middleware
from pawabase_server.db.models import AuthUser, Passkey
from pawabase_server.identity import links, passkeys
from pawabase_server.identity.accounts import Accounts, find_by_email, normalise_email
from pawabase_server.identity.environment import AuthConfig
from pawabase_server.identity.sessions import log_event, start_session
from pawabase_server.routes.identity.auth import config_for, signed_in_user


class Ticket(BaseModel):
    ticket: str = Field(min_length=10, max_length=2048)
    credential: dict[str, Any]


class NewPasskey(Ticket):
    name: str | None = Field(default=None, max_length=100)


class SignInOptions(BaseModel):
    email: str | None = None


def register(r: Router, accounts: Accounts) -> None:
    limits = rate_limit_middleware(
        {"limit": 30, "window": 60}, "akz:passkeys", accounts.settings.redis_url
    )

    def enabled(config: AuthConfig) -> None:
        if not config.passkeys_enabled:
            raise HTTPException(status_code=403, detail="passkeys are disabled")

    async def start(config: AuthConfig, kind: str, challenge: str, user: AuthUser | None) -> str:
        return await links.issue(
            accounts, config, "passkey", user=user, data={"challenge": challenge, "kind": kind}
        )

    # ── a signed-in person's own passkeys ────────────────────────────────

    @r.post(
        "/passkeys/register/options",
        middleware=limits,
        summary="Begin adding a passkey to the signed-in account",
    )
    async def register_options(ctx: HttpContext):
        config = await config_for(accounts, ctx)
        enabled(config)
        user, _ = await signed_in_user(ctx)
        existing = await Passkey.filter(user=user, env=config.env)
        options, challenge = passkeys.registration_options(config, user, existing)
        return {"ticket": await start(config, "register", challenge, user), "options": options}

    @r.post(
        "/passkeys/register/verify",
        request_model=NewPasskey,
        middleware=limits,
        summary="Finish adding a passkey",
    )
    async def register_verify(ctx: HttpContext, body: NewPasskey):
        config = await config_for(accounts, ctx)
        enabled(config)
        user, _ = await signed_in_user(ctx)
        row = await passkeys.spend_ticket(accounts, config, body.ticket, "register")
        if row.user_id != user.id:
            raise HTTPException(status_code=400, detail="the link is invalid or has expired")
        verified = passkeys.verify_registration(config, body.credential, row.data["challenge"])
        credential_id = passkeys.b64u(verified.credential_id)
        if await Passkey.filter(env=config.env, credential_id=credential_id).exists():
            raise HTTPException(status_code=409, detail="this passkey is already registered")
        passkey = await Passkey.create(
            user=user,
            env=config.env,
            credential_id=credential_id,
            public_key=passkeys.b64u(verified.credential_public_key),
            sign_count=verified.sign_count,
            transports=(body.credential.get("response") or {}).get("transports") or [],
            device_type=str(getattr(verified.credential_device_type, "value", "single_device")),
            backed_up=bool(verified.credential_backed_up),
            name=(body.name or "Passkey").strip() or "Passkey",
        )
        await log_event(config.env, "passkey_added", user=user, ctx=ctx)
        await accounts.emit(
            config.env,
            "user.passkey_added",
            {"user_id": str(user.id), "passkey_id": str(passkey.id)},
            actor=str(user.id),
        )
        return created({"passkey": passkeys.view(passkey)})

    @r.get("/passkeys", summary="The signed-in account's passkeys")
    async def list_passkeys(ctx: HttpContext):
        config = await config_for(accounts, ctx)
        user, _ = await signed_in_user(ctx)
        rows = await Passkey.filter(user=user, env=config.env).order_by("created_at")
        return {"data": [passkeys.view(row) for row in rows]}

    @r.delete("/passkeys/{passkey_id}", summary="Remove a passkey")
    async def remove_passkey(ctx: HttpContext, passkey_id: str):
        config = await config_for(accounts, ctx)
        user, _ = await signed_in_user(ctx)
        deleted = await Passkey.filter(id=passkey_id, user=user, env=config.env).delete()
        if not deleted:
            raise HTTPException(status_code=404, detail="no such passkey")
        await log_event(config.env, "passkey_removed", user=user, ctx=ctx)
        return {"deleted": True}

    # ── signing in ───────────────────────────────────────────────────────

    @r.post(
        "/passkeys/authenticate/options",
        request_model=SignInOptions,
        middleware=limits,
        summary="Begin signing in with a passkey",
    )
    async def authenticate_options(ctx: HttpContext, body: SignInOptions):
        config = await config_for(accounts, ctx)
        enabled(config)
        allow: list[Passkey] = []
        if body.email:
            user = await find_by_email(config.env, normalise_email(body.email))
            if user is not None:
                allow = await Passkey.filter(user=user, env=config.env)
        # Without an address the device offers whichever passkey it holds here; with one, only that account's.
        # An address with no passkeys gets the open prompt too, so the answer does not say whether it has an account.
        options, challenge = passkeys.authentication_options(config, allow or None)
        return {"ticket": await start(config, "login", challenge, None), "options": options}

    @r.post(
        "/passkeys/authenticate/verify",
        request_model=Ticket,
        middleware=limits,
        summary="Sign in with a passkey",
    )
    async def authenticate_verify(ctx: HttpContext, body: Ticket):
        config = await config_for(accounts, ctx)
        user = await passkeys.sign_in(accounts, config, body.ticket, body.credential, ctx)
        # The device checked the person and holds the key: two factors, so no second challenge.
        return await start_session(accounts, config, user, method="passkey", ctx=ctx, aal="aal2")
