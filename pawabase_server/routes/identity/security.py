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
from pawabase_server.db.models import AuthUser, Identity, LoginEvent, SsoConnection
from pawabase_server.environments import keys as project_keys
from pawabase_server.identity import federation, links, mfa, oauth, org_access, sso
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


class SsoLookup(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    organization: str | None = Field(default=None, max_length=63)


def _error_redirect(target: str | None, code: str) -> object:
    if target:
        return redirect(f"{target}#{urlencode({'error': code})}")
    raise HTTPException(status_code=400, detail=f"sign-in failed: {code}")


def register(r: Router, accounts: Accounts) -> None:
    mfa_limits = rate_limit_middleware(
        {"limit": 10, "window": 60}, "akz:mfa", accounts.settings.redis_url
    )
    lookup_limits = rate_limit_middleware(
        {"limit": 30, "window": 60}, "akz:sso", accounts.settings.redis_url
    )

    async def provider_config(
        config: AuthConfig, provider: str
    ) -> tuple[AuthConfig, SsoConnection | None]:
        """This request's configuration, knowing *provider* as an enterprise connection when it is one."""
        connection = await sso.by_name(config.env, provider)
        if connection is None:
            return config, None
        return await sso.with_connection(accounts, config, connection), connection

    @r.post(
        "/sso/lookup",
        request_model=SsoLookup,
        summary="Which enterprise sign-in serves this email or organization",
        tags=["oauth"],
        middleware=lookup_limits,
    )
    async def sso_lookup(ctx: HttpContext, body: SsoLookup):
        config = await config_for(accounts, ctx)
        if body.email:
            connection = await sso.for_email(config.env, body.email)
        elif body.organization:
            connection = await sso.for_organization(config.env, body.organization)
        else:
            raise HTTPException(status_code=422, detail="send an email or an organization")
        if connection is None:
            raise HTTPException(status_code=404, detail="no enterprise sign-in for this address")
        return {
            "connection": connection.name,
            "type": connection.type,
            "organization": {
                "slug": connection.organization.slug,
                "name": connection.organization.name,
            },
            "required": connection.required,
            "url": f"{public_base(config)}/auth/v1/authorize/{config.env}/{connection.name}",
        }

    # ── OAuth (browser navigations: the environment is in the path) ──────

    @r.get("/authorize/{env}/{provider}", summary="Start a social sign-in", tags=["oauth"])
    async def start(ctx: HttpContext, env: str, provider: str):
        # The environment may be named by its project (and its name there), as clients built on project keys do.
        env = await project_keys.full_name(env) or env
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
        config, connection = await provider_config(config, provider)
        if connection is not None and not sso.usable(connection):
            return _error_redirect(redirect_to, "connection_unavailable")
        settings = config.providers.get(provider) or {}
        if connection is not None and federation.kind_of(settings) == "saml":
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
        connection: SsoConnection | None = None,
    ):
        """A provider vouched for a person: find or create them, link the identity, and start a session or an MFA challenge.

        Through an enterprise connection the address must be at one of the organization's verified domains, the person is made
        a member of it (just in time), and the session is scoped to it."""
        env = config.env
        target = state.get("redirect_to")
        if target and not config.redirect_allowed(target):
            target = None
        trusted = bool(profile.email_verified) or bool(connection and connection.trust_email)
        if connection is not None:
            domains = await sso.verified_domains(connection.organization_id)
            if org_access.email_domain(profile.email) not in domains:
                return _error_redirect(
                    target or config.site_url or None, "email_domain_not_allowed"
                )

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
        if user is None and profile.email and trusted:
            # Only a verified address may attach a new identity to an existing account.
            user = await find_by_email(env, profile.email)
        created = False
        if user is None:
            # An organization's own login creates its people even when public sign-up is off.
            if not config.signup_enabled and connection is None:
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
                    verified=trusted,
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
        used = sso.method(provider) if connection is not None else f"oauth:{provider}"
        if created:
            await accounts.emit(
                env,
                "user.created",
                {"user_id": str(user.id), "email": user.email, "method": used},
                actor=str(user.id),
            )
        if state.get("link"):
            return (
                redirect(f"{target}#{urlencode({'linked': provider})}")
                if target
                else {"linked": provider}
            )
        org: str | None = None
        if connection is not None:
            try:
                org, joined = await sso.provision(connection, user, profile.raw)
            except HTTPException as refused:
                if refused.status_code != 409:
                    raise
                return _error_redirect(target, "organization_full")
            if joined:
                await accounts.emit(
                    env,
                    "organization.member_joined",
                    {"organization": org, "user_id": str(user.id), "via": "sso"},
                    actor=str(user.id),
                )
        if user.mfa_enabled and config.mfa_enabled:
            challenge = await mfa.challenge_payload(
                accounts, config, user, data={"method": used, "org": org}
            )
            payload = {"mfa_required": "true", "mfa_token": challenge["mfa_token"]}
        else:
            try:
                session = await start_session(accounts, config, user, method=used, ctx=ctx, org=org)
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
        config, connection = await provider_config(await load_config(accounts, env), provider)
        if connection is not None and not sso.usable(connection):
            return _error_redirect(config.site_url or None, "connection_unavailable")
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
                method=sso.method(provider) if connection is not None else f"oauth:{provider}",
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
        return await finish_federated(ctx, config, provider, profile, state, connection)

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
        connection = await sso.by_name(env, provider)
        if connection is None or connection.type != "saml":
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
        config, connection = await provider_config(await load_config(accounts, env), provider)
        if connection is None or connection.type != "saml" or not sso.usable(connection):
            raise HTTPException(status_code=404, detail="no such SAML connection")
        settings = config.providers[provider]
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
                env, "sign_in", method=sso.method(provider), success=False, reason=exc.code, ctx=ctx
            )
            return _error_redirect(target or config.site_url or None, exc.code)
        return await finish_federated(
            ctx,
            config,
            provider,
            profile,
            {"redirect_to": target, "link": data.get("link")},
            connection,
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
        # Like emailed codes, an authenticator app is offered only while its strategy is switched on.
        if "totp" not in mfa.methods_offered(config):
            raise HTTPException(status_code=403, detail="authenticator apps are not available")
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
