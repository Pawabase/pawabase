"""Sign-up, sign-in (password, refresh, MFA), sign-out and the current user."""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Any, Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from pawabase_server.core.context import require_context
from pawabase_server.core.principal import Principal
from pawabase_server.core.ratelimit import rate_limit_middleware
from pawabase_server.db.models import AuthUser
from pawabase_server.identity import devices, legal, links, mfa, passkeys, signup_form, user_keys
from pawabase_server.identity import emails as auth_emails
from pawabase_server.identity.accounts import (
    Accounts,
    create_account,
    find_by_email,
    find_by_identifier,
    get_user,
    is_locked,
    normalise_email,
    password_expired,
    record_failure,
    set_password,
    user_view,
)
from pawabase_server.identity.environment import AuthConfig, load_config
from pawabase_server.identity.sessions import (
    KEEP,
    log_event,
    refresh_session,
    require_membership,
    revoke_all,
    revoke_session,
    start_session,
)


class SignUp(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(min_length=1, max_length=1024)
    username: str | None = Field(default=None, max_length=150)
    name: str = Field(default="", max_length=200)
    data: dict[str, Any] = Field(default_factory=dict, description="Initial user_metadata")
    accepted_terms: bool = Field(
        default=False, description="Required when the environment lists required legal documents"
    )
    redirect_to: str | None = None


class TokenRequest(BaseModel):
    grant_type: Literal["password", "refresh_token", "mfa"] = "password"
    email: str | None = None
    password: str | None = None
    refresh_token: str | None = None
    mfa_token: str | None = None
    remember_device: bool = False
    code: str | None = None
    #: An organization slug the tokens should be issued for. On refresh, switches
    #: the session's organization (``null`` leaves it); omit to keep it.
    org: str | None = Field(default=None, max_length=63)


class CodeExchange(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    #: The secret the app made the code's challenge from, when the sign-in began with a ``code_challenge``.
    code_verifier: str | None = Field(default=None, max_length=256)


class UserUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    avatar_url: str | None = Field(default=None, max_length=2048)
    data: dict[str, Any] | None = Field(default=None, description="Merged into user_metadata")
    password: str | None = Field(default=None, max_length=1024)
    current_password: str | None = None
    email: str | None = None


class Logout(BaseModel):
    scope: Literal["local", "global", "others"] = "local"


async def config_for(accounts: Accounts, ctx: HttpContext) -> AuthConfig:
    context = require_context(ctx)
    return await load_config(accounts, context.env)


async def authenticate_password(
    accounts: Accounts,
    config: AuthConfig,
    email: str | None,
    password: str | None,
    org: str | None,
    ctx: HttpContext,
) -> tuple[AuthUser, dict[str, Any] | None]:
    """Check an email and password, with lockout and logging.

    Returns ``(user, None)`` when the person is who they say, or ``(user, challenge)`` when a second factor is needed first.
    """
    if not email or not password:
        raise HTTPException(status_code=400, detail="email and password are required")
    email = email.strip().lower()
    user = await find_by_identifier(config, email)
    refusal = HTTPException(status_code=400, detail="invalid email or password")
    if user is None:
        await log_event(
            config.env, "sign_in", email=email, success=False, reason="unknown email", ctx=ctx
        )
        raise refusal
    if is_locked(user):
        await log_event(config.env, "sign_in", user=user, success=False, reason="locked", ctx=ctx)
        raise HTTPException(status_code=429, detail="too many failed attempts; try again later")
    if not user.check_password(password):
        await record_failure(
            user,
            *config.lockout(accounts.settings.lockout_threshold, accounts.settings.lockout_minutes),
        )
        await log_event(
            config.env, "sign_in", user=user, success=False, reason="wrong password", ctx=ctx
        )
        raise refusal
    if user.is_disabled:
        await log_event(config.env, "sign_in", user=user, success=False, reason="disabled", ctx=ctx)
        raise HTTPException(status_code=403, detail="this account is disabled")
    if config.require_email_verification and user.email_verified_at is None:
        raise HTTPException(status_code=403, detail="confirm your email address first")
    if password_expired(config, user):
        raise HTTPException(
            status_code=403,
            detail={
                "message": "your password has expired; use “Forgot password” to choose a new one",
                "code": "password_expired",
            },
        )
    if user.mfa_enabled and config.mfa_enabled and not await devices.is_trusted(config, user, ctx):
        await require_membership(config, user, org)
        challenge = await mfa.challenge_payload(
            accounts, config, user, data={"method": "password", "org": org}
        )
        await log_event(config.env, "mfa_challenge", user=user, ctx=ctx)
        return user, challenge
    return user, None


async def verify_second_factor(
    accounts: Accounts,
    config: AuthConfig,
    mfa_token: str | None,
    code: str | None,
    ctx: HttpContext,
) -> tuple[AuthUser, str, str | None, str]:
    """Check a second-factor code against a challenge. Returns ``(user, method, org, factor used)``; the challenge is then spent."""
    if not mfa_token or not code:
        raise HTTPException(status_code=400, detail="mfa_token and code are required")
    row = await links.consume(accounts, config, "mfa", mfa_token, peek=True)
    user = row.user
    if user is None or user.is_disabled:
        raise HTTPException(status_code=400, detail="the challenge is no longer valid")
    used = await mfa.verify(accounts, user, code)
    if used is None:
        await record_failure(
            user,
            *config.lockout(accounts.settings.lockout_threshold, accounts.settings.lockout_minutes),
        )
        await log_event(
            config.env, "mfa_verify", user=user, success=False, reason="wrong code", ctx=ctx
        )
        raise HTTPException(status_code=400, detail="the code is not valid")
    await links.consume(accounts, config, "mfa", mfa_token)
    return user, (row.data or {}).get("method", "password"), (row.data or {}).get("org"), used


async def signed_in_user(ctx: HttpContext) -> tuple[AuthUser, Principal]:
    context = require_context(ctx)
    principal = ctx.scope.get("user")
    if not isinstance(principal, Principal) or principal.kind != "user":
        raise HTTPException(status_code=401, detail="sign in first")
    user = await get_user(context.env, principal.identity)
    if user is None or user.is_disabled:
        raise HTTPException(status_code=401, detail="the account is not available")
    return user, principal


def register(r: Router, accounts: Accounts) -> None:
    limits = rate_limit_middleware(
        {"limit": 30, "window": 60}, "akz:auth", accounts.settings.redis_url
    )

    @r.get("/settings", summary="What this environment offers for sign-in")
    async def settings(ctx: HttpContext):
        config = await config_for(accounts, ctx)
        return {
            "signup_enabled": config.signup_enabled,
            "email_verification_required": config.require_email_verification,
            "magic_link_enabled": config.magic_link_enabled,
            "email_code_enabled": config.email_code_enabled,
            "anonymous_enabled": config.anonymous_enabled,
            "passkeys_enabled": config.passkeys_enabled and passkeys.AVAILABLE,
            "mfa_enabled": config.mfa_enabled,
            "providers": config.enabled_providers(),
            "password_policy": {
                "kind": config.password_policy,
                "min_length": config.password_min_length,
            },
        }

    @r.post("/signup", request_model=SignUp, middleware=limits, summary="Create an account")
    async def signup(ctx: HttpContext, body: SignUp):
        config = await config_for(accounts, ctx)
        if not config.signup_enabled:
            raise HTTPException(status_code=403, detail="sign-up is disabled")
        if body.redirect_to and not config.redirect_allowed(body.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        collected = signup_form.collect(
            config.signup_form,
            {
                **body.data,
                "name": body.name or body.data.get("name"),
                "username": body.username or body.data.get("username"),
            },
            config.branding.get("signup_fields"),
        )
        if collected.problems:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "the sign-up form is incomplete",
                    "problems": collected.problems,
                },
            )
        # The API enforces the documents listed under Legal; the branding's older terms links only gate the hosted page.
        docs = legal.documents(config.legal)
        if refusal := legal.problem(docs, body.accepted_terms):
            raise HTTPException(status_code=422, detail=refusal)
        user = await create_account(
            config,
            email=body.email,
            password=body.password,
            app_metadata={"consent": record}
            if (record := legal.consent(config.legal, docs))
            else None,
            username=collected.username or body.username,
            phone=collected.phone,
            name=collected.name or body.name,
            user_metadata={**body.data, **collected.metadata},
            max_users=accounts.max_users(config.env),
        )
        await accounts.emit(
            config.env,
            "user.created",
            {"user_id": str(user.id), "email": user.email, "method": "password"},
            actor=str(user.id),
        )
        if config.require_email_verification:
            token = await links.issue(accounts, config, "verify", user=user)
            await auth_emails.send(
                accounts,
                config,
                "verify",
                user.email,
                link=links.link(config, "verify", token, body.redirect_to),
            )
            return created(
                {"user": await user_view(user), "session": None, "verification_required": True}
            )
        session = await start_session(accounts, config, user, method="password", ctx=ctx)
        return created({**session, "verification_required": False})

    @r.post(
        "/token",
        request_model=TokenRequest,
        middleware=limits,
        summary="Sign in, refresh, or complete MFA",
    )
    async def token(ctx: HttpContext, body: TokenRequest):
        config = await config_for(accounts, ctx)
        grant = ctx.query_params.get("grant_type") or body.grant_type
        if grant == "refresh_token":
            if not body.refresh_token:
                raise HTTPException(status_code=400, detail="refresh_token is required")
            return await refresh_session(
                accounts,
                config,
                body.refresh_token,
                ctx=ctx,
                org=body.org if "org" in body.model_fields_set else KEEP,
            )
        if grant == "mfa":
            return await _complete_mfa(ctx, config, body)
        user, challenge = await authenticate_password(
            accounts, config, body.email, body.password, body.org, ctx
        )
        if challenge is not None:
            return challenge
        return await start_session(accounts, config, user, method="password", ctx=ctx, org=body.org)

    async def _complete_mfa(ctx: HttpContext, config: AuthConfig, body: TokenRequest):
        user, method, org, used = await verify_second_factor(
            accounts, config, body.mfa_token, body.code, ctx
        )
        session = await start_session(
            accounts, config, user, method=method, ctx=ctx, aal="aal2", org=org or body.org
        )
        session["mfa_method"] = used
        if body.remember_device and await devices.trust(config, user, ctx):
            session["device_trusted_days"] = config.policy("devices")["remember_days"]
        return session

    @r.post(
        "/token/exchange",
        request_model=CodeExchange,
        middleware=limits,
        summary="Exchange the code a hosted sign-in page returned for a session",
    )
    async def exchange_code(ctx: HttpContext, body: CodeExchange):
        config = await config_for(accounts, ctx)
        row = await links.consume(accounts, config, "code", body.code)
        data = row.data or {}
        challenge = data.get("challenge")
        if challenge:
            digest = hashlib.sha256((body.code_verifier or "").encode()).digest()
            if not hmac.compare_digest(
                base64.urlsafe_b64encode(digest).rstrip(b"=").decode(), challenge
            ):
                raise HTTPException(status_code=400, detail="the code verifier does not match")
        user = row.user
        if user is None or user.is_disabled:
            raise HTTPException(status_code=400, detail="the account is not available")
        session = await start_session(
            accounts,
            config,
            user,
            method=data.get("method", "password"),
            ctx=ctx,
            aal=data.get("aal", "aal1"),
            org=data.get("org"),
            device_key=data.get("device"),
        )
        if data.get("trust"):
            await devices.trust(config, user, ctx, key=data.get("device"))
        return session

    @r.post(
        "/logout",
        request_model=Logout,
        summary="Sign out this session, all sessions, or all others",
    )
    async def logout(ctx: HttpContext, body: Logout):
        user, principal = await signed_in_user(ctx)
        current = principal.claims.get("sid")
        if body.scope == "global":
            await revoke_all(user)
        elif body.scope == "others":
            from pawabase_server.identity.sessions import list_sessions

            for session in await list_sessions(user):
                if session["id"] != current:
                    await revoke_session(user, session["id"])
        elif current:
            await revoke_session(user, current)
        await log_event(user.env, "sign_out", user=user, method=body.scope, ctx=ctx)
        await accounts.emit(
            user.env,
            "session.revoked",
            {"user_id": str(user.id), "scope": body.scope},
            actor=str(user.id),
        )
        return {"signed_out": True, "scope": body.scope}

    @r.get("/user", summary="The signed-in user")
    async def me(ctx: HttpContext):
        user, principal = await signed_in_user(ctx)
        return {
            **await user_view(user),
            "aal": principal.claims.get("aal"),
            "session_id": principal.claims.get("sid"),
        }

    @r.patch("/user", request_model=UserUpdate, summary="Update the signed-in user")
    async def update_me(ctx: HttpContext, body: UserUpdate):
        user, principal = await signed_in_user(ctx)
        if (body.password is not None or body.email is not None) and str(
            principal.claims.get("sid", "")
        ).startswith(user_keys.SESSION_PREFIX):
            raise HTTPException(
                status_code=403, detail="an API key cannot change a password or email"
            )
        config = await load_config(accounts, user.env)
        changed: list[str] = []
        if body.name is not None:
            user.name = body.name
            changed.append("name")
        if body.avatar_url is not None:
            user.avatar_url = body.avatar_url
            changed.append("avatar_url")
        if body.data is not None:
            existing = user.user_metadata or {}
            collected = signup_form.collect(
                config.signup_form, body.data, config.branding.get("signup_fields"), partial=True
            )
            problems = list(collected.problems)
            locked = set(signup_form.resolved(config.signup_form)["locked"])
            for key in locked & set(body.data):
                if existing.get(key) not in (None, "") and existing.get(key) != body.data[key]:
                    problems.append(f"{key} can only be changed by an administrator")
            if problems:
                raise HTTPException(
                    status_code=422,
                    detail={"message": "the profile is not valid", "problems": problems},
                )
            user.user_metadata = {**existing, **body.data, **collected.metadata}
            changed.append("user_metadata")
        if body.password is not None:
            if user.has_usable_password() and not user.check_password(body.current_password or ""):
                raise HTTPException(status_code=400, detail="current_password is wrong")
            await set_password(config, user, body.password)
            changed.append("password")
        await user.save()
        if body.email is not None:
            email = normalise_email(body.email)
            if await find_by_email(user.env, email):
                raise HTTPException(status_code=409, detail="that email is in use")
            token = await links.issue(accounts, config, "email_change", user=user, email=email)
            await auth_emails.send(
                accounts,
                config,
                "email_change",
                email,
                link=links.link(config, "email_change", token),
            )
            changed.append("email (pending confirmation)")
        if "password" in changed:
            await accounts.emit(
                user.env,
                "user.password_changed",
                {"user_id": str(user.id)},
                actor=str(user.id),
            )
        await accounts.emit(
            user.env,
            "user.updated",
            {"user_id": str(user.id), "changed": changed},
            actor=str(user.id),
        )
        return {**await user_view(user), "changed": changed}
