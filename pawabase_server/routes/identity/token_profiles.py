"""Integration token issuance and a read-only Studio preview."""

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext
from sillo.exceptions import HTTPException

from pawabase_server.db.models import JWTToken, SessionInfo
from pawabase_server.environments import keys as project_keys
from pawabase_server.identity import token_profiles as profiles
from pawabase_server.identity.accounts import get_user
from pawabase_server.identity.environment import load_config


class IssueRequest(BaseModel):
    profile: str = Field(min_length=1, max_length=63)


class PreviewRequest(BaseModel):
    profile: profiles.Profile
    user_id: str = Field(min_length=1, max_length=64)
    org: str | None = Field(default=None, max_length=63)


def register(r, accounts):
    from pawabase_server.core.ratelimit import rate_limit_middleware
    from pawabase_server.routes.identity.auth import config_for, signed_in_user

    limits = rate_limit_middleware(
        {"limit": 60, "window": 60}, "akz:integration", accounts.settings.redis_url
    )

    @r.get("/token-keys/{env}/jwks", summary="Public keys for integration tokens")
    async def keys(ctx: HttpContext, env: str):
        env = await project_keys.full_name(env) or env
        await load_config(accounts, env)
        return profiles.jwks(accounts.settings.jwt_master_secret, env)

    @r.post(
        "/token-profiles/issue",
        request_model=IssueRequest,
        middleware=limits,
        summary="Issue an integration token from a token profile",
    )
    async def issue(ctx: HttpContext, body: IssueRequest):
        user, principal = await signed_in_user(ctx)
        config = await config_for(accounts, ctx)
        session = await SessionInfo.get_or_none(
            env=config.env, user=user, family=principal.claims.get("sid", ""), revoked_at=None
        )
        active = (
            session is not None
            and await JWTToken.filter(
                user_id=user.id,
                token_family=session.family,
                token_type="refresh",
                revoked=False,
                consumed_at=None,
                expires_at__gt=datetime.now(UTC),
            ).exists()
        )
        if not active:
            raise HTTPException(status_code=401, detail="an active sign-in session is required")
        raw = next((p for p in config.token_profiles if p.get("name") == body.profile), None)
        if raw is None:
            raise HTTPException(status_code=404, detail="no such token profile")
        try:
            profile = profiles.Profile.model_validate(raw)
            context = await profiles.context_for(
                config, user, org=session.org, aal=principal.claims.get("aal", "aal1")
            )
            result = profiles.issue(
                accounts.settings.jwt_master_secret,
                config,
                profile,
                context,
                user_id=user.id,
                session_id=session.family,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await accounts.emit(
            config.env,
            "token_profile.issued",
            {"profile": profile.name, "audience": profile.audience},
            actor=str(user.id),
        )
        return result


def register_admin(r, accounts, *, gate: Any, prefix: str, tag: str):
    @r.post(
        f"{prefix}/token-profiles/preview",
        auth=gate,
        tags=[tag],
        request_model=PreviewRequest,
        summary="Preview resolved token claims without signing a token",
    )
    async def preview(ctx: HttpContext, env: str, body: PreviewRequest):
        config = await load_config(accounts, env)
        user = await get_user(env, body.user_id)
        if user is None or user.is_disabled:
            raise HTTPException(status_code=404, detail="no available user with that ID")
        try:
            context = await profiles.context_for(config, user, org=body.org)
            claims = profiles.render(body.profile, context)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        now = int(datetime.now(UTC).timestamp())
        return {
            "claims": {
                **claims,
                "sub": str(user.id),
                "iss": profiles.issuer(config),
                "aud": body.profile.audience,
                "iat": now,
                "nbf": now,
                "exp": now + body.profile.ttl,
                "typ": "integration",
                "env": env,
                "profile": body.profile.name,
                "sid": "preview-session",
                "jti": "preview-only",
                "aal": "aal1",
            },
            "signing": profiles.jwks(accounts.settings.jwt_master_secret, env),
            "notes": [
                "Preview only; no token was issued.",
                "MFA assurance and session ID come from the actual session at issuance.",
            ],
        }
