"""Invoking flows over HTTP (``/flows/v1``)."""

from __future__ import annotations

import json
from typing import Any

from gatekit import policy_context, require_context
from sillo import HttpContext, Router
from sillo import json as json_response
from sillo.auth.exceptions import AuthenticationFailed, PermissionDenied
from sillo.exceptions import HTTPException

from flowrun.container import Flowrun
from flowrun.flows import FlowError
from flowrun.flows.execution import NotFound, run_flow
from flowrun.platform.errors import error_body


async def _json_body(ctx: HttpContext) -> Any:
    raw = await ctx.body
    if not raw or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="the body must be JSON") from exc


async def _enforce(ctx: HttpContext, engine: Any, policy: Any, body: Any = None) -> dict[str, Any]:
    context = policy_context(ctx, input=body)
    decision = await engine.check(policy, context)
    if not decision:
        if not context["auth"]["authenticated"]:
            raise AuthenticationFailed("Authentication required")
        raise PermissionDenied(decision.reason)
    return context


def _flow_http_policy(flow: Any) -> tuple[str | None, Any]:
    """The direct-invocation trigger of a flow and its policy.

    Only flows with a ``trigger.http`` node that has no ``path`` can be invoked
    directly; path-bound triggers are served by custom routes.
    """
    for node in flow.definition.get("nodes", []):
        data = node.get("data") or {}
        config = data.get("config") or {}
        if data.get("block") == "trigger.http" and not config.get("path"):
            return node["id"], config.get("policy") or "authenticated"
    return None, None


def register(app: Any, platform: Flowrun) -> None:
    f = Router(prefix="/flows/v1", tags=["flows"])

    @f.post("/{name}", summary="Invoke a flow directly")
    async def invoke_flow(ctx: HttpContext, name: str):
        context = require_context(ctx)
        state = await platform.state_for(context)
        flow = state.flows.get(name)
        entry, policy = _flow_http_policy(flow) if flow else (None, None)
        if flow is None or entry is None:
            raise HTTPException(status_code=404, detail=f"no directly invocable flow {name!r}")
        body = await _json_body(ctx)
        decided = await _enforce(ctx, state.engine, policy, body)
        try:
            run = await run_flow(
                platform, state, name, body, trigger="http", auth=decided["auth"], credential=decided["credential"],
                entry=entry, request_id=ctx.headers.get("x-request-id"),
            )
        except NotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FlowError as exc:
            code = (
                (exc.details or {}).get("code", "error")
                if exc.code == "raised" and isinstance(exc.details, dict)
                else exc.code
            )
            return json_response(error_body(code, exc.message, None if exc.code == "raised" else exc.details), status_code=exc.status)
        if run.response is not None:
            return json_response(run.response.body, status_code=run.response.status, headers=run.response.headers or None)
        return {"data": run.result()}

    app.mount_router(f)
