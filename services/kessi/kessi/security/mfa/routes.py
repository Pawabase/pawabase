"""``/auth/v1/mfa``: second factors for the signed-in person, and finishing the setup a sign-in is waiting on."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from kessi.container import kessi_of, route_limit
from kessi.control.environments.config import AuthConfig
from kessi.control.gate.deps import config_for, signed_in_user
from kessi.identity.links import service as links
from kessi.identity.sessions.service import elevate, log_event, start_session
from kessi.security.mfa import service as mfa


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


def register(r: Router) -> None:
    mfa_limits = [route_limit("akz:mfa", 10, 60)]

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
    async def setup_start(ctx: HttpContext, payload: SetupStart):
        config = await config_for(ctx)
        _, started = await mfa.setup_begin(kessi_of(ctx), config, payload.mfa_token, payload.method)
        return started

    @r.post(
        "/mfa/setup/complete",
        request_model=SetupFinish,
        middleware=mfa_limits,
        summary="Finish that setup with its first code and receive the session",
        tags=["mfa"],
    )
    async def setup_complete(ctx: HttpContext, payload: SetupFinish):
        config = await config_for(ctx)
        user, data, codes = await mfa.setup_finish(kessi_of(ctx), config, payload.mfa_token, payload.code)
        await log_event(config.env, "mfa_enrolled", user=user, method="setup", ctx=ctx)
        session = await start_session(
            kessi_of(ctx),
            config,
            user,
            method=data.get("method", "password"),
            ctx=ctx,
            aal="aal2",
            org=data.get("org") or payload.org,
        )
        return {**session, "recovery_codes": codes}

    @r.post(
        "/mfa/challenge",
        request_model=ChallengeBody,
        middleware=mfa_limits,
        summary="Email a sign-in code for a pending second-factor challenge",
        tags=["mfa"],
    )
    async def send_challenge(ctx: HttpContext, payload: ChallengeBody):
        config = await config_for(ctx)
        row = await links.consume(kessi_of(ctx), config, "mfa", payload.mfa_token, peek=True)
        user = row.user
        if user is None or "email" not in await mfa.kinds(user):
            raise HTTPException(
                status_code=400, detail="email codes are not set up for this account"
            )
        await mfa.send_email_code(kessi_of(ctx), config, user)
        return {"sent": True}

    @r.post(
        "/mfa/email/enroll",
        summary="Start enrolling emailed codes",
        tags=["mfa"],
        middleware=mfa_limits,
    )
    async def enroll_email(ctx: HttpContext):
        user, _ = await signed_in_user(ctx)
        config = await kessi_of(ctx).config(user.env)
        if not config.mfa_enabled or "email" not in mfa.methods_offered(config):
            raise HTTPException(status_code=403, detail="emailed codes are not available")
        return await mfa.begin(kessi_of(ctx), config, user, "email")

    @r.post("/mfa/totp/enroll", summary="Start enrolling an authenticator app", tags=["mfa"])
    async def enroll(ctx: HttpContext):
        user, _ = await signed_in_user(ctx)
        config = await kessi_of(ctx).config(user.env)
        if not config.mfa_enabled:
            raise HTTPException(status_code=403, detail="MFA is disabled for this environment")
        # Like emailed codes, an authenticator app is offered only while its strategy is switched on.
        if "totp" not in mfa.methods_offered(config):
            raise HTTPException(status_code=403, detail="authenticator apps are not available")
        return await mfa.enroll(kessi_of(ctx), user, config.project_name or "Pawabase")

    @r.post(
        "/mfa/totp/verify",
        request_model=CodeBody,
        middleware=mfa_limits,
        summary="Confirm enrolment with a code",
        tags=["mfa"],
    )
    async def confirm(ctx: HttpContext, payload: CodeBody):
        user, principal = await signed_in_user(ctx)
        config = await kessi_of(ctx).config(user.env)
        codes = await mfa.confirm(kessi_of(ctx), user, payload.code, backup_codes=backup_count(config))
        if codes is None:
            raise HTTPException(status_code=400, detail="the code is not valid")
        if principal.claims.get("sid"):
            await elevate(user, principal.claims["sid"])
        await log_event(user.env, "mfa_enrolled", user=user, method="totp", ctx=ctx)
        await kessi_of(ctx).emit(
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
    async def disable(ctx: HttpContext, payload: CodeBody):
        user, _ = await signed_in_user(ctx)
        if not user.mfa_enabled:
            return {"enabled": False}
        if await mfa.verify(kessi_of(ctx), user, payload.code) is None:
            raise HTTPException(status_code=400, detail="the code is not valid")
        await mfa.disable(user)
        await kessi_of(ctx).emit(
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
    async def new_codes(ctx: HttpContext, payload: CodeBody):
        user, _ = await signed_in_user(ctx)
        config = await kessi_of(ctx).config(user.env)
        if not user.mfa_enabled or await mfa.verify(kessi_of(ctx), user, payload.code) not in (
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
        config = await kessi_of(ctx).config(user.env)
        return {
            "enabled": user.mfa_enabled,
            "aal": principal.claims.get("aal"),
            "factors": await mfa.kinds(user),
            "methods": mfa.methods_offered(config),
            "required": config.policy("mfa")["require"] != "off",
            "recovery_codes_remaining": await mfa.remaining_recovery_codes(user),
        }
