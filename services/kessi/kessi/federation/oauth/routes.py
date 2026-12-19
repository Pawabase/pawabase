"""``/auth/v1``: social and enterprise sign-in (OAuth, OpenID Connect, SAML), finding a company login, and linking identities."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, html, no_content, redirect
from sillo.exceptions import HTTPException
from sillo_oauth import OAuthError, authorize_url, complete, state_cookie_name

from kessi.access.orgs import access as org_access
from kessi.container import Kessi, kessi_of, route_limit
from kessi.control.environments.config import AuthConfig
from kessi.control.environments.service import short_name
from kessi.control.gate.deps import config_for, signed_in_user
from kessi.federation.oauth import federation
from kessi.federation.oauth import service as oauth
from kessi.federation.sso import service as sso
from kessi.federation.sso.models import SsoConnection
from kessi.identity.accounts.models import Identity, User
from kessi.identity.accounts.service import create_account, find_by_email
from kessi.identity.links import service as links
from kessi.identity.sessions.service import log_event, start_session
from kessi.platform.crypto.passwords import usable
from kessi.security.mfa import service as mfa


class SsoLookup(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    organization: str | None = Field(default=None, max_length=63)


def _error_redirect(target: str | None, code: str) -> object:
    if target:
        return redirect(f"{target}#{urlencode({'error': code})}")
    raise HTTPException(status_code=400, detail=f"sign-in failed: {code}")


def register(r: Router) -> None:
    lookup_limits = [route_limit("akz:sso", 30, 60)]

    async def provider_config(k: Kessi, config: AuthConfig, provider: str) -> tuple[AuthConfig, SsoConnection | None]:
        """This request's configuration, knowing *provider* as an enterprise connection when it is one."""
        connection = await sso.by_name(config.env, provider)
        if connection is None:
            return config, None
        return await sso.with_connection(k, config, connection), connection

    @r.post(
        "/sso/lookup",
        request_model=SsoLookup,
        summary="Which enterprise sign-in serves this email or organization",
        tags=["oauth"],
        middleware=lookup_limits,
    )
    async def sso_lookup(ctx: HttpContext, payload: SsoLookup):
        config = await config_for(ctx)
        if payload.email:
            connection = await sso.for_email(config.env, payload.email)
        elif payload.organization:
            connection = await sso.for_organization(config.env, payload.organization)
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
        env = short_name(kessi_of(ctx).settings.project_ref, env)
        config = await kessi_of(ctx).config(env)
        redirect_to = ctx.query_params.get("redirect_to") or config.site_url or None
        if redirect_to and not config.redirect_allowed(redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        link_token = ctx.query_params.get("link_token")
        state = (
            {"redirect_to": redirect_to, "link": link_token}
            if link_token
            else {"redirect_to": redirect_to}
        )
        config, connection = await provider_config(kessi_of(ctx), config, provider)
        if connection is not None and not sso.usable(connection):
            return _error_redirect(redirect_to, "connection_unavailable")
        settings = config.providers.get(provider) or {}
        if connection is not None and federation.kind_of(settings) == "saml":
            return await start_saml(ctx, config, provider, redirect_to, link_token)
        try:
            await federation.prepare(config, provider)
        except federation.FederationError as exc:
            return _error_redirect(redirect_to, exc.code)
        provider_obj = oauth.build_provider(kessi_of(ctx), config, provider)
        authorize = authorize_url(provider_obj, return_to=json.dumps(state))
        secure = config.public_url.startswith("https://")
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
        user: User | None = identity.user if identity else None
        if state.get("link"):
            row = await links.consume(kessi_of(ctx), config, "link", state["link"])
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
                    kessi_of(ctx),
                    config,
                    email=profile.email,
                    password=None,
                    username=profile.username,
                    name=profile.name or "",
                    verified=trusted,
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
            await kessi_of(ctx).emit(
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
            await kessi_of(ctx).emit(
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
                await kessi_of(ctx).emit(
                    env,
                    "organization.member_joined",
                    {"organization": org, "user_id": str(user.id), "via": "sso"},
                    actor=str(user.id),
                )
        if user.mfa_enabled and config.mfa_enabled:
            challenge = await mfa.challenge_payload(
                kessi_of(ctx), config, user, data={"method": used, "org": org}
            )
            payload = {"mfa_required": "true", "mfa_token": challenge["mfa_token"]}
        else:
            try:
                session = await start_session(kessi_of(ctx), config, user, method=used, ctx=ctx, org=org)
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
        config, connection = await provider_config(kessi_of(ctx), await kessi_of(ctx).config(env), provider)
        if connection is not None and not sso.usable(connection):
            return _error_redirect(config.site_url or None, "connection_unavailable")
        try:
            await federation.prepare(config, provider)
        except federation.FederationError as exc:
            return _error_redirect(config.site_url or None, exc.code)
        provider_obj = oauth.build_provider(kessi_of(ctx), config, provider)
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
        return config.public_url.rstrip("/")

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
            kessi_of(ctx),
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
        config = await kessi_of(ctx).config(env)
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
        config, connection = await provider_config(kessi_of(ctx), await kessi_of(ctx).config(env), provider)
        if connection is None or connection.type != "saml" or not sso.usable(connection):
            raise HTTPException(status_code=404, detail="no such SAML connection")
        settings = config.providers[provider]
        form = await ctx.form
        encoded, relay = str(form.get("SAMLResponse") or ""), str(form.get("RelayState") or "")
        try:
            row = await links.consume(kessi_of(ctx), config, "saml", relay)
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
        config = await kessi_of(ctx).config(user.env)
        provider = ctx.query_params.get("provider", "")
        oauth.build_provider(kessi_of(ctx), config, provider)
        ticket = await links.issue(kessi_of(ctx), config, "link", user=user, data={"linking": provider})
        base = config.public_url.rstrip("/")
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
        if not usable(user.password) and await Identity.filter(user=user).count() <= 1:
            raise HTTPException(
                status_code=409, detail="set a password before removing your only sign-in method"
            )
        await identity.delete()
        await kessi_of(ctx).emit(
            user.env,
            "identity.unlinked",
            {"user_id": str(user.id), "provider": identity.provider},
            actor=str(user.id),
        )
        return no_content()
