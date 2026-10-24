"""OAuth sign-in and linking, MFA, sessions, and sign-in history for the user."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Literal
from urllib.parse import urlencode

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, html, no_content, redirect
from sillo.exceptions import HTTPException
from sillo_oauth import OAuthError, authorize_url, complete, state_cookie_name

from pawabase_server.core.ratelimit import rate_limit_middleware
from pawabase_server.db.models import AuthUser, Identity, LoginEvent
from pawabase_server.identity import federation, links, mfa, oauth
from pawabase_server.identity.accounts import Accounts, create_account, find_by_email
from pawabase_server.identity.environment import AuthConfig, load_config
from pawabase_server.identity.sessions import (
    elevate,
    list_sessions,
    log_event,
    revoke_session,
    start_session,
)
from pawabase_server.routes.identity.auth import config_for, signed_in_user


class CodeBody(BaseModel):
    code: str = Field(min_length=6, max_length=32)


class SetupStart(BaseModel):
    mfa_token: str = Field(min_length=1, max_length=2048)
    method: Literal["totp", "email"]


class SetupFinish(BaseModel):
    mfa_token: str = Field(min_length=1, max_length=2048)
    code: str = Field(min_length=6, max_length=32)
    org: str | None = Field(default=None, max_length=63)


class ChallengeBody(BaseModel):
    mfa_token: str = Field(min_length=1, max_length=2048)


def _error_redirect(target: str | None, code: str) -> object:
    if target:
        return redirect(f"{target}#{urlencode({'error': code})}")
    raise HTTPException(status_code=400, detail=f"sign-in failed: {code}")


def register(r: Router, accounts: Accounts) -> None:
    mfa_limits = rate_limit_middleware(
        {"limit": 10, "window": 60}, "akz:mfa", accounts.settings.redis_url
    )

    # ── OAuth (browser navigations: the environment is in the path) ──────

    @r.get("/authorize/{env}/{provider}", summary="Start a social sign-in", tags=["oauth"])
    async def start(ctx: HttpContext, env: str, provider: str):
        config = await load_config(accounts, env)
        redirect_to = ctx.query_params.get("redirect_to") or config.site_url or None
        if redirect_to and not config.redirect_allowed(redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        link_token = ctx.query_params.get("link_token")
        state = (
            {"redirect_to": redirect_to, "link": link_token}
            if link_token
            else {"redirect_to": redirect_to}
        )
        settings = config.providers.get(provider) or {}
        if federation.kind_of(settings) == "saml" and provider in config.enabled_providers():
            return await start_saml(ctx, config, provider, redirect_to, link_token)
        try:
            await federation.prepare(config, provider)
        except federation.FederationError as exc:
            return _error_redirect(redirect_to, exc.code)
        provider_obj = oauth.build_provider(accounts, config, provider)
        authorize = authorize_url(provider_obj, return_to=json.dumps(state))
        secure = (config.public_url or accounts.settings.public_url).startswith("https://")
        if provider == "apple":
            # Apple answers with a cross-site POST, which a Lax cookie would not travel on.
            cookie = authorize.cookie_kwargs(secure=True, samesite="none")
        else:
            cookie = authorize.cookie_kwargs(secure=secure)
        return redirect(authorize.url).set_cookie(**cookie)

    async def finish_federated(
        ctx: HttpContext,
        config: AuthConfig,
        provider: str,
        profile: Any,
        state: dict[str, Any],
    ):
        """A provider vouched for a person: find or create them, link the identity, and start a session or an MFA challenge."""
        env = config.env
        target = state.get("redirect_to")
        if target and not config.redirect_allowed(target):
            target = None
        if not federation.allowed_domain(config.providers.get(provider) or {}, profile.email):
            return _error_redirect(target or config.site_url or None, "email_domain_not_allowed")

        identity = (
            await Identity.filter(env=env, provider=provider, subject=profile.subject)
            .prefetch_related("user")
            .first()
        )
        user: AuthUser | None = identity.user if identity else None
        if state.get("link"):
            row = await links.consume(accounts, config, "link", state["link"])
            if identity is not None and identity.user_id != row.user_id:
                return _error_redirect(target, "identity_already_linked")
            user = row.user
        if user is None and profile.email and profile.email_verified:
            # Only a verified address may attach a new identity to an existing account.
            user = await find_by_email(env, profile.email)
        created = False
        if user is None:
            if not config.signup_enabled:
                return _error_redirect(target, "signup_disabled")
            if not profile.email:
                return _error_redirect(target, "email_required")
            if await find_by_email(env, profile.email):
                return _error_redirect(target, "email_unverified_conflict")
            try:
                user = await create_account(
                    config,
                    email=profile.email,
                    password=None,
                    username=profile.username,
                    name=profile.name or "",
                    verified=bool(profile.email_verified),
                    max_users=accounts.max_users(config.env),
                )
            except HTTPException as refused:
                if refused.status_code != 403:
                    raise
                return _error_redirect(target, "signup_restricted")
            user.avatar_url = profile.avatar_url
            await user.save(update_fields=["avatar_url"])
            created = True
        if user.is_disabled:
            return _error_redirect(target, "account_disabled")
        mapped = getattr(profile, "metadata", None)
        if mapped:
            user.user_metadata = {**(user.user_metadata or {}), **mapped}
            await user.save(update_fields=["user_metadata"])
        now = datetime.now(UTC)
        if identity is None:
            await Identity.create(
                user=user,
                env=env,
                provider=provider,
                subject=profile.subject,
                email=profile.email,
                email_verified=bool(profile.email_verified),
                data=profile.raw or {},
                last_sign_in_at=now,
            )
            await accounts.emit(
                env,
                "identity.linked",
                {"user_id": str(user.id), "provider": provider},
                actor=str(user.id),
            )
        else:
            identity.last_sign_in_at = now
            identity.data = profile.raw or identity.data
            await identity.save(update_fields=["last_sign_in_at", "data"])
        if created:
            await accounts.emit(
                env,
                "user.created",
                {"user_id": str(user.id), "email": user.email, "method": f"oauth:{provider}"},
                actor=str(user.id),
            )
        if state.get("link"):
            return (
                redirect(f"{target}#{urlencode({'linked': provider})}")
                if target
                else {"linked": provider}
            )
        if user.mfa_enabled and config.mfa_enabled:
            challenge = await mfa.challenge_payload(
                accounts, config, user, data={"method": f"oauth:{provider}"}
            )
            payload = {"mfa_required": "true", "mfa_token": challenge["mfa_token"]}
        else:
            try:
                session = await start_session(
                    accounts, config, user, method=f"oauth:{provider}", ctx=ctx
                )
            except HTTPException as refused:
                detail = refused.detail
                if not (isinstance(detail, dict) and detail.get("code") == "mfa_setup_required"):
                    raise
                payload = {"mfa_setup_required": "true", "mfa_token": detail["mfa_token"]}
            else:
                payload = {
                    k: session[k]
                    for k in ("access_token", "refresh_token", "expires_in", "token_type")
                }
        if target:
            return redirect(f"{target}#{urlencode(payload)}")
        return payload

    async def finish_oauth(
        ctx: HttpContext,
        env: str,
        provider: str,
        values: dict[str, Any],
        who: dict[str, Any] | None = None,
    ):
        """Finish a social sign-in from the callback's values (its query, or the form a provider posts)."""
        config = await load_config(accounts, env)
        try:
            await federation.prepare(config, provider)
        except federation.FederationError as exc:
            return _error_redirect(config.site_url or None, exc.code)
        provider_obj = oauth.build_provider(accounts, config, provider)
        try:
            profile = await complete(
                provider_obj,
                code=values.get("code"),
                state=values.get("state"),
                cookie_value=ctx.cookies.get(state_cookie_name(provider_obj)),
                error=values.get("error"),
                error_description=values.get("error_description"),
            )
        except OAuthError as exc:
            await log_event(
                env,
                "sign_in",
                method=f"oauth:{provider}",
                success=False,
                reason=exc.code,
                ctx=ctx,
            )
            return _error_redirect(config.site_url or None, exc.code)
        if who and not profile.name:
            # Apple names a person only the first time, in the form it posts.
            name = who.get("name") or {}
            full = " ".join(part for part in (name.get("firstName"), name.get("lastName")) if part)
            if full:
                profile = replace(profile, name=full)
        try:
            state = json.loads(profile.return_to or "{}")
        except ValueError:
            state = {}
        return await finish_federated(ctx, config, provider, profile, state)

    @r.get(
        "/callback/{env}/{provider}",
        summary="Finish a social sign-in",
        tags=["oauth"],
        exclude_from_schema=True,
    )
    async def callback(ctx: HttpContext, env: str, provider: str):
        return await finish_oauth(ctx, env, provider, dict(ctx.query_params))

    @r.post(
        "/callback/{env}/{provider}",
        summary="Finish a social sign-in that answers with a posted form (Apple)",
        tags=["oauth"],
        exclude_from_schema=True,
    )
    async def callback_form(ctx: HttpContext, env: str, provider: str):
        form = await ctx.form
        values = {
            key: str(form.get(key))
            for key in ("code", "state", "error", "error_description")
            if form.get(key)
        }
        who: dict[str, Any] | None = None
        if form.get("user"):
            try:
                who = json.loads(str(form.get("user")))
            except ValueError:
                who = None
        return await finish_oauth(ctx, env, provider, values, who)

    # ── SAML 2.0 ─────────────────────────────────────────────────────────

    def public_base(config: AuthConfig) -> str:
        return (config.public_url or accounts.settings.public_url).rstrip("/")

    async def start_saml(
        ctx: HttpContext,
        config: AuthConfig,
        provider: str,
        redirect_to: str | None,
        link_token: str | None,
    ):
        settings = config.providers[provider]
        entity = federation.sp_entity_id(public_base(config), config.env, provider)
        acs = federation.acs_url(public_base(config), config.env, provider)
        try:
            xml, request_id = federation.authn_request(settings, entity=entity, acs=acs)
        except KeyError:
            return _error_redirect(redirect_to, "provider_misconfigured")
        ticket = await links.issue(
            accounts,
            config,
            "saml",
            data={"request_id": request_id, "redirect_to": redirect_to, "link": link_token},
        )
        return redirect(federation.redirect_url(settings["idp_sso_url"], xml, ticket))

    @r.get(
        "/saml/{env}/{provider}/metadata",
        summary="SAML service provider metadata",
        tags=["saml"],
    )
    async def saml_metadata(ctx: HttpContext, env: str, provider: str):
        config = await load_config(accounts, env)
        if federation.kind_of(config.providers.get(provider) or {}) != "saml":
            raise HTTPException(status_code=404, detail="no such SAML connection")
        return html(
            federation.metadata_xml(public_base(config), env, provider),
            headers={"content-type": "application/samlmetadata+xml"},
        )

    @r.post(
        "/saml/{env}/{provider}/acs",
        summary="SAML assertion consumer service",
        tags=["saml"],
        exclude_from_schema=True,
    )
    async def saml_acs(ctx: HttpContext, env: str, provider: str):
        config = await load_config(accounts, env)
        settings = config.providers.get(provider) or {}
        if federation.kind_of(settings) != "saml" or provider not in config.enabled_providers():
            raise HTTPException(status_code=404, detail="no such SAML connection")
        form = await ctx.form
        encoded, relay = str(form.get("SAMLResponse") or ""), str(form.get("RelayState") or "")
        try:
            row = await links.consume(accounts, config, "saml", relay)
        except HTTPException:
            return _error_redirect(config.site_url or None, "saml_state")
        data = row.data or {}
        target = data.get("redirect_to")
        try:
            profile = federation.parse_response(
                encoded,
                settings,
                entity=federation.sp_entity_id(public_base(config), env, provider),
                acs=federation.acs_url(public_base(config), env, provider),
                request_id=data.get("request_id", ""),
            )
        except federation.FederationError as exc:
            await log_event(
                env, "sign_in", method=f"saml:{provider}", success=False, reason=exc.code, ctx=ctx
            )
            return _error_redirect(target or config.site_url or None, exc.code)
        return await finish_federated(
            ctx, config, provider, profile, {"redirect_to": target, "link": data.get("link")}
        )

    @r.post(
        "/identities/link",
        summary="Get a URL that links a provider to this account",
        tags=["oauth"],
    )
    async def link_identity(ctx: HttpContext):
        user, _ = await signed_in_user(ctx)
        config = await load_config(accounts, user.env)
        provider = ctx.query_params.get("provider", "")
        oauth.build_provider(accounts, config, provider)
        ticket = await links.issue(accounts, config, "link", user=user, data={"linking": provider})
        base = (config.public_url or accounts.settings.public_url).rstrip("/")
        query = {
            "link_token": ticket,
            **(
                {"redirect_to": ctx.query_params["redirect_to"]}
                if ctx.query_params.get("redirect_to")
                else {}
            ),
        }
        return {"url": f"{base}/auth/v1/authorize/{user.env}/{provider}?{urlencode(query)}"}

    @r.delete("/identities/{identity_id}", summary="Unlink an identity", tags=["oauth"])
    async def unlink_identity(ctx: HttpContext, identity_id: str):
        identity_id = identity_id.upper()  # ULIDs are case-insensitive
        user, _ = await signed_in_user(ctx)
        identity = await Identity.get_or_none(id=identity_id, user=user)
        if identity is None:
            raise HTTPException(status_code=404, detail="no such identity")
        if not user.has_usable_password() and await Identity.filter(user=user).count() <= 1:
            raise HTTPException(
                status_code=409, detail="set a password before removing your only sign-in method"
            )
        await identity.delete()
        await accounts.emit(
            user.env,
            "identity.unlinked",
            {"user_id": str(user.id), "provider": identity.provider},
            actor=str(user.id),
        )
        return no_content()

    # ── MFA ──────────────────────────────────────────────────────────────

    def backup_count(config: AuthConfig) -> int:
        policy = config.policy("mfa")
        return policy["backup_code_count"] if policy["backup_codes"] else 0

    @r.post(
        "/mfa/setup/start",
        request_model=SetupStart,
        middleware=mfa_limits,
        summary="Start the second-factor setup a sign-in is waiting on",
        tags=["mfa"],
    )
    async def setup_start(ctx: HttpContext, body: SetupStart):
        config = await config_for(accounts, ctx)
        _, started = await mfa.setup_begin(accounts, config, body.mfa_token, body.method)
        return started

    @r.post(
        "/mfa/setup/complete",
        request_model=SetupFinish,
        middleware=mfa_limits,
        summary="Finish that setup with its first code and receive the session",
        tags=["mfa"],
    )
    async def setup_complete(ctx: HttpContext, body: SetupFinish):
        config = await config_for(accounts, ctx)
        user, data, codes = await mfa.setup_finish(accounts, config, body.mfa_token, body.code)
        await log_event(config.env, "mfa_enrolled", user=user, method="setup", ctx=ctx)
        session = await start_session(
            accounts,
            config,
            user,
            method=data.get("method", "password"),
            ctx=ctx,
            aal="aal2",
            org=data.get("org") or body.org,
        )
        return {**session, "recovery_codes": codes}

    @r.post(
        "/mfa/challenge",
        request_model=ChallengeBody,
        middleware=mfa_limits,
        summary="Email a sign-in code for a pending second-factor challenge",
        tags=["mfa"],
    )
    async def send_challenge(ctx: HttpContext, body: ChallengeBody):
        config = await config_for(accounts, ctx)
        row = await links.consume(accounts, config, "mfa", body.mfa_token, peek=True)
        user = row.user
        if user is None or "email" not in await mfa.kinds(user):
            raise HTTPException(
                status_code=400, detail="email codes are not set up for this account"
            )
        await mfa.send_email_code(accounts, config, user)
        return {"sent": True}

    @r.post(
        "/mfa/email/enroll",
        summary="Start enrolling emailed codes",
        tags=["mfa"],
        middleware=mfa_limits,
    )
    async def enroll_email(ctx: HttpContext):
        user, _ = await signed_in_user(ctx)
        config = await load_config(accounts, user.env)
        if not config.mfa_enabled or "email" not in mfa.methods_offered(config):
            raise HTTPException(status_code=403, detail="emailed codes are not available")
        return await mfa.begin(accounts, config, user, "email")

    @r.post("/mfa/totp/enroll", summary="Start enrolling an authenticator app", tags=["mfa"])
    async def enroll(ctx: HttpContext):
        user, _ = await signed_in_user(ctx)
        config = await load_config(accounts, user.env)
        if not config.mfa_enabled:
            raise HTTPException(status_code=403, detail="MFA is disabled for this environment")
        return await mfa.enroll(accounts, user, config.project_name or "Pawabase")

    @r.post(
        "/mfa/totp/verify",
        request_model=CodeBody,
        middleware=mfa_limits,
        summary="Confirm enrolment with a code",
        tags=["mfa"],
    )
    async def confirm(ctx: HttpContext, body: CodeBody):
        user, principal = await signed_in_user(ctx)
        config = await load_config(accounts, user.env)
        codes = await mfa.confirm(accounts, user, body.code, backup_codes=backup_count(config))
        if codes is None:
            raise HTTPException(status_code=400, detail="the code is not valid")
        if principal.claims.get("sid"):
            await elevate(accounts, None, user, principal.claims["sid"])
        await log_event(user.env, "mfa_enrolled", user=user, method="totp", ctx=ctx)
        await accounts.emit(
            user.env,
            "user.mfa_enabled",
            {"user_id": str(user.id)},
            actor=str(user.id),
        )
        return {"enabled": True, "recovery_codes": codes}

    @r.post(
        "/mfa/disable",
        request_model=CodeBody,
        middleware=mfa_limits,
        summary="Turn MFA off (needs a current code)",
        tags=["mfa"],
    )
    async def disable(ctx: HttpContext, body: CodeBody):
        user, _ = await signed_in_user(ctx)
        if not user.mfa_enabled:
            return {"enabled": False}
        if await mfa.verify(accounts, user, body.code) is None:
            raise HTTPException(status_code=400, detail="the code is not valid")
        await mfa.disable(user)
        await accounts.emit(
            user.env,
            "user.mfa_disabled",
            {"user_id": str(user.id)},
            actor=str(user.id),
        )
        return {"enabled": False}

    @r.post(
        "/mfa/recovery-codes",
        request_model=CodeBody,
        middleware=mfa_limits,
        summary="Replace the recovery codes",
        tags=["mfa"],
    )
    async def new_codes(ctx: HttpContext, body: CodeBody):
        user, _ = await signed_in_user(ctx)
        config = await load_config(accounts, user.env)
        if not user.mfa_enabled or await mfa.verify(accounts, user, body.code) not in (
            "totp",
            "email",
        ):
            raise HTTPException(status_code=400, detail="a current code is required")
        return {
            "recovery_codes": await mfa.regenerate_recovery_codes(
                user, backup_count(config) or mfa.RECOVERY_CODE_COUNT
            )
        }

    @r.get("/mfa", summary="MFA status", tags=["mfa"])
    async def status(ctx: HttpContext):
        user, principal = await signed_in_user(ctx)
        config = await load_config(accounts, user.env)
        return {
            "enabled": user.mfa_enabled,
            "aal": principal.claims.get("aal"),
            "factors": await mfa.kinds(user),
            "methods": mfa.methods_offered(config),
            "required": config.policy("mfa")["require"] != "off",
            "recovery_codes_remaining": await mfa.remaining_recovery_codes(user),
        }

    # ── sessions and history ─────────────────────────────────────────────

    @r.get("/sessions", summary="Active sessions", tags=["sessions"])
    async def sessions(ctx: HttpContext):
        user, principal = await signed_in_user(ctx)
        return {"data": await list_sessions(user, current=principal.claims.get("sid"))}

    @r.delete("/sessions/{session_id}", summary="Sign out one session", tags=["sessions"])
    async def end_session(ctx: HttpContext, session_id: str):
        user, _ = await signed_in_user(ctx)
        if not await revoke_session(user, session_id):
            raise HTTPException(status_code=404, detail="no such session")
        await accounts.emit(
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
