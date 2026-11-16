"""Bot protection's own endpoints: the widget, its challenge and redemption, and ``siteverify`` for a form's backend.

The flow for any form (an auth form or one of the application's own):

1. The page loads ``/auth/v1/captcha/widget.js?apikey=<publishable key>`` (or uses the SDK or the UI components).
2. ``POST /captcha/challenge`` says what to solve: Pawabase's puzzle, or the hosted provider's widget.
3. The browser solves it and ``POST /captcha/redeem`` swaps the answer for a pass.
4. The form sends the pass to its backend, which asks ``POST /captcha/siteverify`` (with a secret key) whether it is good.

Auth routes take the pass directly (``x-captcha-token``), so the same widget protects sign-up and sign-in.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

from pydantic import BaseModel, Field, field_validator
from sillo import HttpContext, Router, text
from sillo import json as json_response
from sillo.exceptions import HTTPException

from pawabase_server.core.context import require_context
from pawabase_server.core.ratelimit import rate_limit_middleware
from pawabase_server.identity import captcha
from pawabase_server.identity.accounts import Accounts
from pawabase_server.identity.clientinfo import client_info
from pawabase_server.routes.identity.auth import config_for

WIDGET = Path(__file__).resolve().parent.parent.parent / "identity" / "static" / "captcha.js"


def _action(value: str) -> str:
    if not captcha.is_action(value):
        raise ValueError(
            "action is an auth action (signup, signin, …) or your form's name: lowercase letters, digits, _ and -, up to 32"
        )
    return value


class ChallengeBody(BaseModel):
    action: str = Field(
        default="signin",
        max_length=32,
        description="What is being protected: an auth action (signup, signin, magic_link, email_code, recover, verify_resend, anonymous) or your own form's name, such as contact.",
    )
    email: str | None = Field(
        default=None,
        max_length=255,
        description="The account about to be used (auth actions only), so the answer reflects attempts made on it.",
    )

    _check = field_validator("action")(_action)


class RedeemBody(BaseModel):
    action: str = Field(max_length=32, description="The action the check was solved for.")
    token: str | None = Field(
        default=None,
        max_length=4096,
        description="What the browser solved: the built-in puzzle's answer, or the hosted provider's token. Empty when no check was required.",
    )

    _check = field_validator("action")(_action)


def register(r: Router, accounts: Accounts) -> None:
    # Forms can be busy (an office behind one address), so these allow more than sign-in does.
    limits = rate_limit_middleware(
        {"limit": 90, "window": 60}, "akz:captcha", accounts.settings.redis_url
    )
    script: dict[str, str] = {}

    @r.get("/captcha/widget.js", summary="The bot-protection widget for any web page")
    async def widget(ctx: HttpContext):
        """A script for any page: ``<script src=".../auth/v1/captcha/widget.js?apikey=pb_pk_…" async defer></script>`` and a
        ``<div class="pawabase-captcha" data-action="contact"></div>`` inside the form. It needs no build step and no framework."""
        if "body" not in script:
            script["body"] = WIDGET.read_text(encoding="utf-8")
        return text(
            script["body"],
            headers={
                "content-type": "text/javascript; charset=utf-8",
                "cache-control": "public, max-age=3600",
                "x-content-type-options": "nosniff",
            },
        )

    @r.post(
        "/captcha/challenge",
        request_model=ChallengeBody,
        middleware=limits,
        summary="What to solve before an action",
    )
    async def challenge(ctx: HttpContext, body: ChallengeBody):
        """The check for one action: Pawabase's puzzle, or the provider and its site key. For an auth action ``required`` says whether
        the request would be asked right now; a form always gets a check, whose work is near zero for a visitor who looks ordinary."""
        config = await config_for(accounts, ctx)
        ip, agent = client_info(ctx)
        return await captcha.prepare(
            accounts, config, action=body.action, ip=ip, agent=agent, email=body.email
        )

    @r.post(
        "/captcha/redeem",
        request_model=RedeemBody,
        middleware=limits,
        summary="Swap a solved check for a pass",
    )
    async def redeem(ctx: HttpContext, body: RedeemBody):
        """Check what the browser solved and hand back a single-use pass for the action, good for five minutes. The form sends the pass
        to its backend, which verifies it with ``siteverify``; an auth route takes it as ``x-captcha-token``."""
        config = await config_for(accounts, ctx)
        ip, agent = client_info(ctx)
        decision, granted = await captcha.redeem(
            accounts,
            config,
            action=body.action,
            token=(body.token or "").strip() or None,
            ip=ip,
            agent=agent,
            hostname=captcha.origin_host(ctx),
        )
        if granted is None:
            # a refusal on a form is listed under Bot protection's Activity, like one on a sign-in route
            await captcha.record_refusal(accounts, config, body.action, decision, None, ctx)
            return captcha.refusal(decision)
        return granted

    @r.post("/captcha/siteverify", summary="Verify a pass (for your backend)")
    async def siteverify(ctx: HttpContext):
        """Whether a pass is good. Call it from your server with a secret key. Takes JSON or a form body with ``response`` (the pass),
        and optionally ``remoteip`` (the visitor's address) and ``action`` (the action you expect). Answers 200 either way, with
        ``success`` and Turnstile's error codes, so existing Turnstile and reCAPTCHA client code reads it."""
        context = require_context(ctx)
        if not context.is_service:
            return json_response(
                {
                    "error": "secret_key_required",
                    "message": "siteverify is for your server: call it with a secret key, never from a browser.",
                },
                status_code=403,
            )
        fields = await _fields(ctx)
        token = fields.get("response") or fields.get("token")
        config = await config_for(accounts, ctx)
        return await captcha.siteverify(
            accounts,
            config,
            token=token if isinstance(token, str) else None,
            remoteip=fields.get("remoteip") if isinstance(fields.get("remoteip"), str) else None,
            action=fields.get("action") if isinstance(fields.get("action"), str) else None,
        )


async def _fields(ctx: HttpContext) -> dict[str, Any]:
    """The request's fields, from JSON or a form body (Turnstile's client libraries send a form)."""
    raw = await ctx.body
    if not raw:
        return {}
    kind = (ctx.headers.get("content-type") or "").split(";")[0].strip().lower()
    try:
        if kind == "application/x-www-form-urlencoded":
            return {key: values[0] for key, values in parse_qs(raw.decode()).items() if values}
        parsed = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="send JSON or a form body") from exc
    return parsed if isinstance(parsed, dict) else {}
