"""Verification, password recovery, magic links and email changes.

Requests that email a link always answer the same way whether or not the
address has an account, so the endpoints cannot be used to find out who is
registered.
"""

from __future__ import annotations

import html as html_text
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import urlencode

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, html, redirect
from sillo.exceptions import HTTPException

from kessi.container import Kessi, kessi_of, route_limit
from kessi.control.environments.config import AuthConfig
from kessi.control.gate.deps import config_for
from kessi.identity.accounts.schemas import CAPTCHA_TOKEN
from kessi.identity.accounts.service import (
    create_account,
    find_by_email,
    mark_email_verified,
    normalise_email,
    set_password,
)
from kessi.identity.codes import service as codes
from kessi.identity.emails import service as auth_emails
from kessi.identity.links import service as links
from kessi.identity.sessions.service import log_event, revoke_all, start_session
from kessi.security.captcha import service as captcha
from kessi.security.mfa import service as mfa

SENT = {"sent": True, "message": "If the address has an account, a message is on its way."}


class EmailRequest(BaseModel):
    email: str
    redirect_to: str | None = None
    captcha_token: str | None = CAPTCHA_TOKEN


class MagicLinkRequest(EmailRequest):
    create_user: bool = True


class EmailCodeRequest(BaseModel):
    email: str
    create_user: bool = True
    captcha_token: str | None = CAPTCHA_TOKEN


class EmailCodeVerify(BaseModel):
    email: str
    code: str = Field(min_length=4, max_length=16)


class TokenBody(BaseModel):
    token: str = Field(min_length=10, max_length=2048)


class ResetBody(TokenBody):
    password: str = Field(min_length=1, max_length=1024)


async def complete(
    k: Kessi,
    config: AuthConfig,
    kind: str,
    token: str,
    *,
    ctx: HttpContext,
    password: str | None = None,
) -> dict:
    """Finish a link flow. Returns what the client should receive."""
    if kind == "verify":
        row = await links.consume(kessi_of(ctx), config, "verify", token)
        user = row.user
        if user.email_verified_at is None:
            await mark_email_verified(user)
            await kessi_of(ctx).emit(
                config.env,
                "user.verified",
                {"user_id": str(user.id), "email": user.email},
                actor=str(user.id),
            )
        return await start_session(kessi_of(ctx), config, user, method="email_verification", ctx=ctx)
    if kind == "magic":
        row = await links.consume(kessi_of(ctx), config, "magic", token)
        user = row.user
        if user.is_disabled:
            raise HTTPException(status_code=403, detail="this account is disabled")
        if user.email_verified_at is None:
            await mark_email_verified(user)
        if user.mfa_enabled and config.mfa_enabled:
            return await mfa.challenge_payload(
                kessi_of(ctx), config, user, data={"method": "magic_link"}
            )
        return await start_session(kessi_of(ctx), config, user, method="magic_link", ctx=ctx)
    if kind == "recovery":
        if password is None:
            await links.consume(kessi_of(ctx), config, "recovery", token, peek=True)
            return {"valid": True}
        row = await links.consume(kessi_of(ctx), config, "recovery", token, peek=True)
        user = row.user
        await set_password(kessi_of(ctx), config, user, password)
        await links.consume(kessi_of(ctx), config, "recovery", token)
        user.failed_logins = 0
        user.locked_until = None
        await user.save(
            update_fields=["password", "password_changed_at", "failed_logins", "locked_until"]
        )
        if config.policy("recovery")["revoke_sessions"]:
            await revoke_all(user)
        if config.policy("recovery")["notify_change"]:
            await auth_emails.send(kessi_of(ctx), config, "password_changed", user.email)
        await log_event(config.env, "password_reset", user=user, method="recovery", ctx=ctx)
        await kessi_of(ctx).emit(
            config.env,
            "user.password_reset",
            {"user_id": str(user.id)},
            actor=str(user.id),
        )
        return await start_session(kessi_of(ctx), config, user, method="recovery", ctx=ctx)
    if kind == "email_change":
        row = await links.consume(kessi_of(ctx), config, "email_change", token)
        user = row.user
        if await find_by_email(config.env, row.email):
            raise HTTPException(status_code=409, detail="that email is in use")
        previous = user.email
        user.email = row.email
        user.email_verified_at = datetime.now(UTC)
        await user.save(update_fields=["email", "email_verified_at"])
        await kessi_of(ctx).emit(
            config.env,
            "user.email_changed",
            {"user_id": str(user.id), "from": previous, "to": user.email},
            actor=str(user.id),
        )
        return {"email": user.email, "changed": True}
    raise HTTPException(status_code=404, detail="unknown link type")


def register(r: Router) -> None:
    limits = [route_limit("akz:links", 10, 60)]

    @r.post(
        "/verify/request",
        request_model=EmailRequest,
        middleware=[*limits, *captcha.guard("verify_resend")],
        summary="Send (again) an email verification link",
    )
    async def request_verification(ctx: HttpContext, payload: EmailRequest):
        config = await config_for(ctx)
        user = await find_by_email(config.env, normalise_email(payload.email))
        if user is not None and user.email_verified_at is None:
            token = await links.issue(kessi_of(ctx), config, "verify", user=user)
            await auth_emails.send(
                kessi_of(ctx),
                config,
                "verify",
                user.email,
                link=links.link(config, "verify", token, payload.redirect_to),
            )
        return SENT

    @r.post("/verify", request_model=TokenBody, summary="Confirm an email address")
    async def verify(ctx: HttpContext, payload: TokenBody):
        return await complete(
            kessi_of(ctx), await config_for(ctx), "verify", payload.token, ctx=ctx
        )

    @r.post(
        "/recover",
        request_model=EmailRequest,
        middleware=[*limits, *captcha.guard("recover")],
        summary="Send a password reset link",
    )
    async def recover(ctx: HttpContext, payload: EmailRequest):
        config = await config_for(ctx)
        if not config.policy("recovery")["enabled"]:
            raise HTTPException(status_code=403, detail="password recovery is turned off")
        if payload.redirect_to and not config.redirect_allowed(payload.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        user = await find_by_email(config.env, normalise_email(payload.email))
        if user is not None and not user.is_disabled:
            token = await links.issue(kessi_of(ctx), config, "recovery", user=user)
            await auth_emails.send(
                kessi_of(ctx),
                config,
                "recovery",
                user.email,
                link=links.link(config, "recovery", token, payload.redirect_to),
            )
            await log_event(config.env, "recovery_requested", user=user, ctx=ctx)
        return SENT

    @r.post(
        "/recover/confirm", request_model=ResetBody, summary="Set a new password with a reset link"
    )
    async def recover_confirm(ctx: HttpContext, payload: ResetBody):
        return await complete(
            kessi_of(ctx),
            await config_for(ctx),
            "recovery",
            payload.token,
            ctx=ctx,
            password=payload.password,
        )

    @r.post(
        "/magic-link",
        request_model=MagicLinkRequest,
        middleware=[*limits, *captcha.guard("magic_link")],
        summary="Email a sign-in link",
    )
    async def magic_link(ctx: HttpContext, payload: MagicLinkRequest):
        config = await config_for(ctx)
        if not config.magic_link_enabled:
            raise HTTPException(status_code=403, detail="magic links are disabled")
        if payload.redirect_to and not config.redirect_allowed(payload.redirect_to):
            raise HTTPException(status_code=400, detail="redirect_to is not an allowed URL")
        email = normalise_email(payload.email)
        user = await find_by_email(config.env, email)
        if user is None and payload.create_user and config.signup_enabled:
            user = await create_account(
                kessi_of(ctx),
                config, email=email, password=None
            )
            await kessi_of(ctx).emit(
                config.env,
                "user.created",
                {"user_id": str(user.id), "email": email, "method": "magic_link"},
                actor=str(user.id),
            )
        if user is not None and not user.is_disabled:
            token = await links.issue(kessi_of(ctx), config, "magic", user=user)
            await auth_emails.send(
                kessi_of(ctx),
                config,
                "magic",
                email,
                link=links.link(config, "magic", token, payload.redirect_to),
            )
        return SENT

    @r.post(
        "/email-code",
        request_model=EmailCodeRequest,
        middleware=[*limits, *captcha.guard("email_code")],
        summary="Email a sign-in code",
    )
    async def email_code(ctx: HttpContext, payload: EmailCodeRequest):
        config = await config_for(ctx)
        await codes.send(kessi_of(ctx), config, payload.email, create_user=payload.create_user)
        return SENT

    @r.post(
        "/email-code/verify",
        request_model=EmailCodeVerify,
        middleware=limits,
        summary="Sign in with an emailed code",
    )
    async def email_code_verify(ctx: HttpContext, payload: EmailCodeVerify):
        config = await config_for(ctx)
        user = await codes.redeem(kessi_of(ctx), config, payload.email, payload.code)
        if user.mfa_enabled and config.mfa_enabled:
            return await mfa.challenge_payload(
                kessi_of(ctx), config, user, data={"method": "email_code"}
            )
        return await start_session(kessi_of(ctx), config, user, method="email_code", ctx=ctx)

    @r.post(
        "/magic-link/verify", request_model=TokenBody, summary="Sign in with a magic link token"
    )
    async def magic_verify(ctx: HttpContext, payload: TokenBody):
        return await complete(
            kessi_of(ctx), await config_for(ctx), "magic", payload.token, ctx=ctx
        )

    @r.post("/email/confirm", request_model=TokenBody, summary="Confirm an email change")
    async def email_confirm(ctx: HttpContext, payload: TokenBody):
        return await complete(
            kessi_of(ctx), await config_for(ctx), "email_change", payload.token, ctx=ctx
        )

    # Links opened from an email carry no API key: the environment is in the path.
    @r.get("/links/{env}/{kind}", exclude_from_schema=True)
    async def open_link(
        ctx: HttpContext,
        env: str,
        kind: Literal["verify", "magic", "email_change", "recovery"],
    ):
        config = await kessi_of(ctx).config(env)
        token = ctx.query_params.get("token", "")
        redirect_to = ctx.query_params.get("redirect_to")
        if kind == "recovery":
            # The email link lands on a small built-in page that posts the new password.
            return _reset_page(env, token)
        try:
            result = await complete(kessi_of(ctx), config, kind, token, ctx=ctx)
        except HTTPException as exc:
            return _notice(
                config, "This link cannot be used", str(exc.detail), status_code=exc.status_code
            )
        if redirect_to and config.redirect_allowed(redirect_to) and "access_token" in result:
            fragment = urlencode(
                {
                    k: result[k]
                    for k in ("access_token", "refresh_token", "expires_in", "token_type")
                    if k in result
                }
            )
            return redirect(f"{redirect_to}#{fragment}")
        return _notice(
            config, "You're all set", "You can close this window and return to the application."
        )


def register_keyless_recovery(r: Router) -> None:
    @r.post("/links/{env}/recovery", request_model=ResetBody, exclude_from_schema=True)
    async def recovery_submit(ctx: HttpContext, env: str, payload: ResetBody):
        config = await kessi_of(ctx).config(env)
        result = await complete(
            kessi_of(ctx), config, "recovery", payload.token, ctx=ctx, password=payload.password
        )
        return {"changed": True, "user": result.get("user")}


_HEADERS = {
    "content-security-policy": (
        "default-src 'none'; style-src 'unsafe-inline'; "
        "img-src 'self' https: data:; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "x-frame-options": "DENY",
    "cache-control": "no-store",
}


def _page(title: str, main: str, *, status_code: int = 200):
    """A small self-contained page for the links an email can open."""
    body = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<title>{html_text.escape(title)}</title>"
        "<style>"
        "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#090a0b;"
        "color:#f5f4f2;font:15px/1.5 system-ui,sans-serif}"
        "main{max-width:420px;padding:32px 24px;text-align:center}"
        "h1{font-size:20px;margin:0 0 8px}p{margin:0;color:#a8a5b0}"
        "</style></head><body><main>"
        f"<h1>{html_text.escape(title)}</h1><p>{main}</p>"
        "</main></body></html>"
    )
    return html(body, status_code=status_code, headers=_HEADERS)


def _reset_page(env: str, token: str):
    """The password form an emailed recovery link opens, posting to the keyless recovery endpoint."""
    body = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Choose a new password</title>"
        "<style>"
        "body{margin:0;min-height:100vh;display:grid;place-items:center;background:#090a0b;"
        "color:#f5f4f2;font:15px/1.5 system-ui,sans-serif}"
        "main{width:320px;padding:32px 24px}h1{font-size:20px;margin:0 0 16px}"
        "label{display:block;font-size:13px;color:#a8a5b0;margin:0 0 6px}"
        "input{width:100%;box-sizing:border-box;padding:10px 12px;border-radius:8px;"
        "border:1px solid #3a3a44;background:#141518;color:#f5f4f2;font:inherit}"
        "button{width:100%;margin-top:16px;padding:10px;border:0;border-radius:8px;"
        "background:#ff6b47;color:#090a0b;font-weight:600;font:inherit;cursor:pointer}"
        "#msg{margin:12px 0 0;font-size:13px;min-height:1em}"
        "</style></head><body><main>"
        "<h1>Choose a new password</h1>"
        "<form id='f'><label for='p'>New password</label>"
        "<input id='p' name='password' type='password' minlength='8' required autofocus>"
        "<button type='submit'>Save password</button>"
        "<p id='msg'></p></form>"
        "<script>"
        "document.getElementById('f').addEventListener('submit',async(e)=>{"
        "e.preventDefault();"
        "const msg=document.getElementById('msg');"
        "const res=await fetch('/auth/v1/links/"
        + env
        + "/recovery',{method:'POST',headers:{'content-type':'application/json'},"
        "body:JSON.stringify({token:'"
        + token.replace("\\", "\\\\").replace("'", "\\'")
        + "',password:document.getElementById('p').value})});"
        "msg.textContent=res.ok?'Saved. You can close this window.':"
        "(await res.json().catch(()=>({}))).detail||'Could not save. Try requesting a new link.';"
        "msg.style.color=res.ok?'#7bc98d':'#e08a80'});"
        "</script></main></body></html>"
    )
    return html(body, headers=_HEADERS)


def _notice(config: AuthConfig, title: str, message: str, *, status_code: int = 200):
    """A page that only says something: a link that was used, or one that could not be."""
    return _page(title, html_text.escape(message), status_code=status_code)
