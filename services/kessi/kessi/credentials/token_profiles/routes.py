"""Integration tokens from token profiles (``/auth/v1``), and a read-only preview for Studio (``/admin/v1``)."""

from __future__ import annotations

from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from kessi.container import kessi_of, route_limit
from kessi.control.environments.service import short_name
from kessi.control.gate.deps import config_for, reach, signed_in_user
from kessi.credentials.token_profiles import service as profiles
from kessi.identity.accounts.service import get_user
from kessi.identity.sessions.models import SessionInfo, SessionToken
from kessi.platform.ids import utcnow


class IssueRequest(BaseModel):
    profile: str = Field(min_length=1, max_length=63)


class PreviewRequest(BaseModel):
    profile: profiles.Profile
    user_id: str = Field(min_length=1, max_length=64)
    org: str | None = Field(default=None, max_length=63)



def register(r: Router) -> None:
    @r.get("/token-keys/{env}/jwks", summary="Public keys for integration tokens")
    async def keys(ctx: HttpContext, env: str):
        k = kessi_of(ctx)
        env = short_name(k.settings.project_ref, env)
        await k.config(env)
        return profiles.jwks(k.settings.secret, env)

    @r.post("/token-profiles/issue", request_model=IssueRequest, middleware=[route_limit("akz:integration", 60, 60)], summary="Issue an integration token from a token profile")
    async def issue(ctx: HttpContext, payload: IssueRequest):
        k = kessi_of(ctx)
        user, principal = await signed_in_user(ctx)
        config = await config_for(ctx)
        session = await SessionInfo.get_or_none(env=config.env, user=user, family=principal.claims.get("sid", ""), revoked_at=None)
        active = session is not None and await SessionToken.filter(
            user_id=str(user.id), family=session.family, kind="refresh", revoked=False, consumed_at=None, expires_at__gt=utcnow()
        ).exists()
        if not active:
            raise HTTPException(status_code=401, detail="an active sign-in session is required")
        raw = next((p for p in config.token_profiles if p.get("name") == payload.profile), None)
        if raw is None:
            raise HTTPException(status_code=404, detail="no such token profile")
        try:
            profile = profiles.Profile.model_validate(raw)
            context = await profiles.context_for(config, user, org=session.org, aal=principal.claims.get("aal", "aal1"))
            result = profiles.issue(k.settings.secret, config, profile, context, user_id=user.id, session_id=session.family)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await k.emit(config.env, "token_profile.issued", {"profile": profile.name, "audience": profile.audience}, actor=str(user.id))
        return result


def register_admin(r: Router, *, prefix: str, tag: str, internal: bool) -> None:
    @r.post(f"{prefix}/token-profiles/preview", tags=[tag], request_model=PreviewRequest, summary="Preview resolved token claims without signing a token")
    async def preview(ctx: HttpContext, env: str, payload: PreviewRequest):
        k = kessi_of(ctx)
        config = await reach(ctx, env)
        user = await get_user(env, payload.user_id)
        if user is None or user.is_disabled:
            raise HTTPException(status_code=404, detail="no available user with that ID")
        try:
            context = await profiles.context_for(config, user, org=payload.org)
            claims = profiles.render(payload.profile, context)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        now = int(datetime.now(UTC).timestamp())
        return {
            "claims": {
                **claims,
                "sub": str(user.id),
                "iss": profiles.issuer(config),
                "aud": payload.profile.audience,
                "iat": now,
                "nbf": now,
                "exp": now + payload.profile.ttl,
                "typ": "integration",
                "env": env,
                "profile": payload.profile.name,
                "sid": "preview-session",
                "jti": "preview-only",
                "aal": "aal1",
            },
            "signing": profiles.jwks(k.settings.secret, env),
            "notes": ["Preview only; no token was issued.", "MFA assurance and session ID come from the actual session at issuance."],
        }
