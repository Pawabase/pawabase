"""``/auth/v1/token`` (password, refresh, second factor, client credentials) and ``/auth/v1/logout``."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, no_content
from sillo.exceptions import HTTPException

from kessi.container import Kessi, kessi_of
from kessi.control.environments.config import AuthConfig
from kessi.control.gate.deps import config_for, signed_in_user
from kessi.credentials.machines import service as machines
from kessi.federation.sso import service as sso
from kessi.identity.accounts.models import LoginEvent, User
from kessi.identity.accounts.routes import AUTH_LIMIT
from kessi.identity.accounts.schemas import CAPTCHA_TOKEN
from kessi.identity.accounts.service import (
    find_by_identifier,
    is_locked,
    password_expired,
    record_failure,
)
from kessi.identity.devices import service as devices
from kessi.identity.links import service as links
from kessi.identity.sessions.service import (
    KEEP,
    list_sessions,
    log_event,
    refresh_session,
    require_membership,
    revoke_all,
    revoke_session,
    start_session,
)
from kessi.platform.clientinfo import client_ip
from kessi.platform.crypto import passwords
from kessi.security.captcha import service as captcha
from kessi.security.mfa import service as mfa


class TokenRequest(BaseModel):
    captcha_token: str | None = CAPTCHA_TOKEN
    grant_type: Literal["password", "refresh_token", "mfa", "client_credentials"] = "password"
    email: str | None = None
    password: str | None = None
    refresh_token: str | None = None
    mfa_token: str | None = None
    remember_device: bool = False
    code: str | None = None
    client_id: str | None = Field(default=None, max_length=64)
    client_secret: str | None = Field(default=None, max_length=200)
    scope: str | None = Field(default=None, max_length=2000)
    #: The organization the tokens are for. On refresh it switches the session's organization (``null`` leaves it); omit to keep it.
    org: str | None = Field(default=None, max_length=63)


class Logout(BaseModel):
    scope: Literal["local", "global", "others"] = "local"


async def authenticate_password(
    k: Kessi, config: AuthConfig, email: str | None, password: str | None, org: str | None, ctx: HttpContext
) -> tuple[User, dict[str, Any] | None]:
    """Check an identifier and password, with lockout and logging. Returns ``(user, challenge)`` when a second factor is needed."""
    if not email or not password:
        raise HTTPException(status_code=400, detail="email and password are required")
    email = email.strip().lower()
    user = await find_by_identifier(config, email)
    refusal = HTTPException(status_code=400, detail="invalid email or password")
    if user is None:
        await log_event(config.env, "sign_in", email=email, success=False, reason="unknown email", ctx=ctx)
        raise refusal
    # Said before the password is checked, so the person is sent to their company login straight away.
    await sso.refuse_unless_sso(config.env, user.email, "password")
    if is_locked(user):
        await log_event(config.env, "sign_in", user=user, success=False, reason="locked", ctx=ctx)
        raise HTTPException(status_code=429, detail="too many failed attempts; try again later")
    if not await k.hasher.check(password, user.password):
        await record_failure(user, *config.lockout(k.settings.lockout_threshold, k.settings.lockout_minutes))
        await log_event(config.env, "sign_in", user=user, success=False, reason="wrong password", ctx=ctx)
        raise refusal
    if passwords.needs_upgrade(user.password):
        # The password matched a hash moved in from another platform: keep it kessi's way from now on.
        user.password = await k.hasher.make(password)
        await user.save(update_fields=["password"])
    if user.is_disabled:
        await log_event(config.env, "sign_in", user=user, success=False, reason="disabled", ctx=ctx)
        raise HTTPException(status_code=403, detail="this account is disabled")
    if config.require_email_verification and user.email_verified_at is None:
        raise HTTPException(status_code=403, detail="confirm your email address first")
    if password_expired(config, user):
        raise HTTPException(
            status_code=403, detail={"message": "your password has expired; use “Forgot password” to choose a new one", "code": "password_expired"}
        )
    if user.mfa_enabled and config.mfa_enabled and not await devices.is_trusted(config, user, ctx):
        await require_membership(config, user, org)
        challenge = await mfa.challenge_payload(k, config, user, data={"method": "password", "org": org})
        await log_event(config.env, "mfa_challenge", user=user, ctx=ctx)
        return user, challenge
    return user, None


async def verify_second_factor(k: Kessi, config: AuthConfig, mfa_token: str | None, code: str | None, ctx: HttpContext) -> tuple[User, str, str | None, str]:
    """Check a code against a challenge. Returns ``(user, method, org, factor used)``; the challenge is then spent."""
    if not mfa_token or not code:
        raise HTTPException(status_code=400, detail="mfa_token and code are required")
    row = await links.consume(k, config, "mfa", mfa_token, peek=True)
    user = row.user
    if user is None or user.is_disabled:
        raise HTTPException(status_code=400, detail="the challenge is no longer valid")
    used = await mfa.verify(k, user, code)
    if used is None:
        await record_failure(user, *config.lockout(k.settings.lockout_threshold, k.settings.lockout_minutes))
        await log_event(config.env, "mfa_verify", user=user, success=False, reason="wrong code", ctx=ctx)
        raise HTTPException(status_code=400, detail="the code is not valid")
    await links.consume(k, config, "mfa", mfa_token)
    data = row.data or {}
    return user, data.get("method", "password"), data.get("org"), used


def register(r: Router) -> None:
    @r.post("/token", request_model=TokenRequest, middleware=[AUTH_LIMIT, *captcha.guard("signin")], summary="Sign in, refresh, or complete MFA")
    async def token(ctx: HttpContext, payload: TokenRequest):
        k = kessi_of(ctx)
        config = await config_for(ctx)
        grant = ctx.query_params.get("grant_type") or payload.grant_type
        if grant == "refresh_token":
            if not payload.refresh_token:
                raise HTTPException(status_code=400, detail="refresh_token is required")
            return await refresh_session(k, config, payload.refresh_token, ctx=ctx, org=payload.org if "org" in payload.model_fields_set else KEEP)
        if grant == "mfa":
            user, method, org, used = await verify_second_factor(k, config, payload.mfa_token, payload.code, ctx)
            session = await start_session(k, config, user, method=method, ctx=ctx, aal="aal2", org=org or payload.org)
            session["mfa_method"] = used
            if payload.remember_device and await devices.trust(config, user, ctx):
                session["device_trusted_days"] = config.policy("devices")["remember_days"]
            return session
        if grant == "client_credentials":
            if not payload.client_id or not payload.client_secret:
                raise HTTPException(status_code=400, detail="client_id and client_secret are required")
            try:
                return await machines.client_credentials(
                    k, payload.client_id, payload.client_secret, env=config.env, config=config, ip=client_ip(ctx), scope=payload.scope
                )
            except machines.MachineRefused as exc:
                raise HTTPException(status_code=401, detail=str(exc)) from exc
        user, challenge = await authenticate_password(k, config, payload.email, payload.password, payload.org, ctx)
        if challenge is not None:
            return challenge
        return await start_session(k, config, user, method="password", ctx=ctx, org=payload.org)

    @r.post("/logout", request_model=Logout, summary="Sign out this session, all sessions, or all others")
    async def logout(ctx: HttpContext, payload: Logout):
        k = kessi_of(ctx)
        user, principal = await signed_in_user(ctx)
        current = principal.claims.get("sid")
        if payload.scope == "global":
            await revoke_all(user)
        elif payload.scope == "others":
            for session in await list_sessions(user):
                if session["id"] != current:
                    await revoke_session(user, session["id"])
        elif current:
            await revoke_session(user, current)
        await log_event(user.env, "sign_out", user=user, method=payload.scope, ctx=ctx)
        await k.emit(user.env, "session.revoked", {"user_id": str(user.id), "scope": payload.scope}, actor=str(user.id))
        return {"signed_out": True, "scope": payload.scope}

    @r.get("/sessions", summary="Active sessions", tags=["sessions"])
    async def sessions(ctx: HttpContext):
        user, principal = await signed_in_user(ctx)
        return {"data": await list_sessions(user, current=principal.claims.get("sid"))}

    @r.delete("/sessions/{session_id}", summary="Sign out one session", tags=["sessions"])
    async def end_session(ctx: HttpContext, session_id: str):
        user, _ = await signed_in_user(ctx)
        if not await revoke_session(user, session_id):
            raise HTTPException(status_code=404, detail="no such session")
        await kessi_of(ctx).emit(
            user.env,
            "session.revoked",
            {"user_id": str(user.id), "session_id": session_id},
            actor=str(user.id),
        )
        return no_content()

    @r.get("/history", summary="Recent sign-in activity", tags=["sessions"])
    async def history(ctx: HttpContext):
        user, _ = await signed_in_user(ctx)
        events = await LoginEvent.filter(env=user.env, user_id=user.id).order_by("-id").limit(50)
        return {
            "data": [
                {
                    "kind": e.kind,
                    "method": e.method,
                    "success": e.success,
                    "reason": e.reason,
                    "ip": e.ip,
                    "user_agent": e.user_agent,
                    "at": e.created_at.isoformat(),
                }
                for e in events
            ]
        }
