"""Failures and traces over ``/ops/v1``: what the station's monitor reads (tendo hands its old ``/agent/v1/traces`` paths on to these)."""

from __future__ import annotations

from gatekit import require_service
from sillo import HttpContext, Router, json

from nesto.container import nesto_of
from nesto.observe.common import minutes_param
from nesto.observe.traces import service as traces


def register(r: Router) -> None:
    @r.get("/traces/failures", summary="Everything that failed, newest first: requests, jobs, flows, webhooks, mail")
    async def trace_failures(ctx: HttpContext):
        context = require_service(ctx)
        await nesto_of(ctx).observe.requests.drain()
        q = ctx.query_params
        try:
            limit = int(q.get("limit", 100))
        except ValueError:
            return json({"error": "invalid", "message": "limit is a whole number"}, status_code=400)
        services = [s.strip() for s in (q.get("service") or "").split(",") if s.strip()] or None
        env = q.get("env")
        if env and not context.reaches(env):
            return json({"error": "forbidden", "message": "This API key does not reach this environment"}, status_code=403)
        return await traces.failures(
            nesto_of(ctx), minutes=minutes_param(ctx), after=q.get("after"), env=env or _only(context), project=q.get("project"), services=services,
            query=q.get("q"), limit=limit,
        )  # fmt: skip

    @r.get("/traces/top", summary="The failures that repeat most in the window")
    async def trace_top(ctx: HttpContext):
        context = require_service(ctx)
        await nesto_of(ctx).observe.requests.drain()
        env = ctx.query_params.get("env")
        if env and not context.reaches(env):
            return json({"error": "forbidden", "message": "This API key does not reach this environment"}, status_code=403)
        return {"data": await traces.top(nesto_of(ctx), minutes=minutes_param(ctx), env=env or _only(context), project=ctx.query_params.get("project"))}

    @r.get("/traces/{ref}", summary="One trace: a request id, or job:, flow:, event:, webhook: or mail: and an id")
    async def trace_one(ctx: HttpContext, ref: str):
        context = require_service(ctx)
        await nesto_of(ctx).observe.requests.drain()
        try:
            return await traces.trace(nesto_of(ctx), ref, env=_only(context))
        except traces.TraceNotFound:
            return json({"error": "not_found", "message": f"nothing recorded for {ref!r}"}, status_code=404)


def _only(context) -> str | None:
    """The one environment a key held to one may look in; ``None`` looks in all of them."""
    return None if len(context.environments) != 1 else context.environments[0]
