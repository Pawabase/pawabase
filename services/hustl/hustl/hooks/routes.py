"""Inbound webhooks (``/hooks/v1/{env}/{slug}``)."""

from __future__ import annotations

import hmac
import re
from datetime import UTC, datetime
from typing import Any

from gatekit import client_ip
from sillo import HttpContext, Router, accepted
from sillo.exceptions import HTTPException

from hustl.container import Hustl
from hustl.hooks import inbound
from hustl.hooks.models import InboundHook
from hustl.hooks.outbound import (
    verify_plain_hmac,
    verify_signature,
    verify_timestamped_hmac,
)

MAX_HOOK_BYTES = 1024 * 1024


def register(app: Any, platform: Hustl) -> None:
    r = Router(prefix="/hooks/v1", tags=["webhooks"])

    @r.post("/{env}/{slug}", summary="Receive an inbound webhook")
    async def receive(ctx: HttpContext, env: str, slug: str):
        if slug == "sendly":
            raise HTTPException(status_code=404, detail="Not found")
        state = await platform.state(env)
        hook = state.inbound_hooks.get(slug)
        if hook is None or not hook.enabled:
            raise HTTPException(status_code=404, detail="Not found")
        body = await ctx.body
        headers = {k.lower(): v for k, v in ctx.headers.items()}
        ip = client_ip(ctx)

        async def refuse(status: int, detail: str):
            await inbound.record(env, hook, status="rejected", http_status=status, headers=headers, body=body, error=detail, ip=ip)
            raise HTTPException(status_code=status, detail=detail)

        if len(body) > MAX_HOOK_BYTES:
            await refuse(413, "payload too large")
        if hook.verification != "none":
            secret = platform.box.open(hook.secret_ciphertext or "", env)
            provided = headers.get(hook.signature_header.lower(), "")
            if not provided:
                await refuse(401, f"no signature: the {hook.signature_header} header was missing")
            if hook.verification == "hmac-sha256":
                valid = verify_plain_hmac(secret, body, provided)
            elif hook.verification == "hmac-sha512":
                valid = verify_plain_hmac(secret, body, provided, algorithm="sha512")
            elif hook.verification == "hmac-sha256-ts":
                stamp = headers.get(re.sub(r"signature(-v\d+)?$", "timestamp", hook.signature_header.lower()), "")
                valid = verify_timestamped_hmac(secret, body, provided, stamp)
            elif hook.verification == "pawabase":
                valid = verify_signature(secret, body, provided)
            else:
                valid = hmac.compare_digest(provided, secret)
            if not valid:
                await refuse(401, "invalid signature")
        await InboundHook.filter(id=hook.id).update(received=hook.received + 1, last_received_at=datetime.now(UTC))
        given = inbound.envelope(slug, dict(ctx.headers.items()), body, hook.signature_header)
        try:
            result = await inbound.start(platform, state, env, hook, given)
        except Exception as exc:
            status = getattr(exc, "status_code", None) or getattr(exc, "status", None) or 500
            await inbound.record(
                env, hook, status="failed", http_status=int(status), headers=headers, body=body,
                error=getattr(exc, "detail", None) or getattr(exc, "message", None) or str(exc), ip=ip,
            )
            raise
        await inbound.record(env, hook, status="accepted", http_status=202, headers=headers, body=body, result=result, ip=ip)
        return accepted({"accepted": True, **result})

    app.mount_router(r)
