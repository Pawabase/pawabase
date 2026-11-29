"""Inbound webhooks (``/hooks/v1/{env}/{slug}``) and public docs."""

from __future__ import annotations

import hmac
import json
import re
from datetime import UTC, datetime
from typing import Any

from sillo import HttpContext, Query, Router, accepted, html
from sillo import json as json_response
from sillo.exceptions import HTTPException
from sillo.openapi import Atlas
from sillo.openapi.ui import DocsContext

from pawabase_server import integrations
from pawabase_server.apidocs.environment import environment_document
from pawabase_server.automation.webhooks import (
    verify_plain_hmac,
    verify_signature,
    verify_timestamped_hmac,
)
from pawabase_server.compiler.build import REST_PREFIX
from pawabase_server.core.context import SCOPE_KEY
from pawabase_server.db.models import InboundHook
from pawabase_server.environments import keys as project_keys
from pawabase_server.flows import FlowError
from pawabase_server.platform import Platform
from pawabase_server.projects import quotas

MAX_HOOK_BYTES = 1024 * 1024


def register(app: Any, platform: Platform) -> None:
    r = Router(prefix="/hooks/v1", tags=["webhooks"])

    @r.post("/{env}/{slug}", summary="Receive an inbound webhook")
    async def receive(ctx: HttpContext, env: str, slug: str):
        state = await platform.state(env)
        if slug in state.integrations:
            # An installed integration's own webhook (Bachs): Pawabase's code checks the signature and acts on it.
            raw = await ctx.body
            if len(raw) > MAX_HOOK_BYTES:
                raise HTTPException(status_code=413, detail="payload too large")
            try:
                answer = await integrations.handle_hook(
                    platform, state, slug, raw, {k.lower(): v for k, v in ctx.headers.items()}
                )
            except FlowError as exc:  # a refusal (bad signature, not connected) or Bachs unreachable: answer it, so Bachs retries when it should
                raise HTTPException(
                    status_code=exc.status if 400 <= exc.status < 600 else 500, detail=exc.message
                ) from exc
            if answer is not None:
                return json_response(answer)
        hook = state.inbound_hooks.get(slug)
        if hook is None or not hook.enabled:
            raise HTTPException(status_code=404, detail="Not found")
        body = await ctx.body
        if len(body) > MAX_HOOK_BYTES:
            raise HTTPException(status_code=413, detail="payload too large")
        if hook.verification != "none":
            secret = platform.box.open(hook.secret_ciphertext or "", env)
            provided = ctx.headers.get(hook.signature_header.lower(), "")
            if hook.verification == "hmac-sha256":
                valid = bool(provided) and verify_plain_hmac(secret, body, provided)
            elif hook.verification == "hmac-sha512":
                valid = bool(provided) and verify_plain_hmac(
                    secret, body, provided, algorithm="sha512"
                )
            elif hook.verification == "hmac-sha256-ts":
                # The timestamp header sits beside the signature header: x-bachs-signature, x-bachs-timestamp.
                stamp = ctx.headers.get(
                    re.sub(r"signature(-v\d+)?$", "timestamp", hook.signature_header.lower()), ""
                )
                valid = bool(provided) and verify_timestamped_hmac(secret, body, provided, stamp)
            elif hook.verification == "pawabase":
                valid = bool(provided) and verify_signature(secret, body, provided)
            else:
                valid = bool(provided) and hmac.compare_digest(provided, secret)
            if not valid:
                raise HTTPException(status_code=401, detail="invalid signature")
        try:
            payload: Any = json.loads(body) if body else None
        except ValueError:
            payload = {"raw": body.decode("utf-8", "replace")}
        await InboundHook.filter(id=hook.id).update(
            received=hook.received + 1, last_received_at=datetime.now(UTC)
        )
        headers = {
            k: v
            for k, v in ctx.headers.items()
            if k.lower().startswith(("x-", "user-agent", "content-type"))
            and k.lower() != hook.signature_header.lower()
        }
        envelope = {"hook": slug, "headers": headers, "body": payload}
        if hook.target_type == "flow":
            from pawabase_server.automation.jobs.flows import RunFlowJob

            await quotas.check_count(state, "max_queued_jobs")
            job_id = await platform.dispatch(
                RunFlowJob,
                env=env,
                target=hook.target,
                source="webhook",
                flow=hook.target,
                input=envelope,
                trigger="webhook",
                auth={"authenticated": False, "kind": "webhook"},
            )
            return accepted({"accepted": True, "job_id": job_id})
        event_id = await platform.emit(state, hook.target, envelope, actor=f"hook:{slug}")
        return accepted({"accepted": True, "event_id": event_id})

    app.mount_router(r)

    # Liveness check for the environment the apikey belongs to. Requires a valid
    # apikey: the gateway must have resolved it to a context before the request
    # even reaches here, so a 200 proves both that the key works and that the
    # environment loads and compiles. ``?environment=`` is optional; naming a
    # different environment than the key's is refused.
    @app.get("/health/v1", tags=["health"])
    async def env_health(
        ctx: HttpContext,
        environment: str | None = Query(
            None, type=str, description="The environment name, e.g. development or production."
        ),
    ):
        context = ctx.scope.get(SCOPE_KEY)
        if context is None or (environment and context.env != environment):
            raise HTTPException(status_code=401, detail="Authentication required")
        state = await platform.state(context.env)
        await state.compiled()
        return {"status": "ok", "env": context.env}

    d = Router(prefix="/docs/v1", tags=["docs"], exclude_from_schema=True)

    async def public_state(env: str):
        # Named by its full name, or by its project (and its name there).
        env = await project_keys.full_name(env) or env
        state = await platform.state(env)
        if not state.settings.get("public_docs"):
            raise HTTPException(status_code=404, detail="Not found")
        return state

    @d.get("/{env}/openapi.json")
    async def public_openapi(ctx: HttpContext, env: str):
        from sillo.core.http.response import BaseResponse

        state = await public_state(env)
        compiled = await state.compiled()
        spec = environment_document(compiled, state, REST_PREFIX)
        return BaseResponse(body=json.dumps(spec).encode(), content_type="application/json")

    @d.get("/{env}")
    async def public_docs(ctx: HttpContext, env: str):
        state = await public_state(env)
        compiled = await state.compiled()
        document = environment_document(compiled, state, REST_PREFIX)
        info = document.get("info", {})
        page = Atlas(title=f"{platform.settings.project_name} API").render(
            DocsContext(
                openapi_url=f"/docs/v1/{env}/openapi.json",
                title=info.get("title", "API"),
                version=info.get("version", ""),
                description=info.get("description", ""),
                config=compiled.openapi_config if hasattr(compiled, "openapi_config") else None,
            )
        )
        return html(page)

    app.mount_router(d)
