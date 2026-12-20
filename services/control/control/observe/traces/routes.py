"""Failures and traces over ``/ops/v1``: what the station's monitor reads (backups hands its old ``/agent/v1/traces`` paths on to these)."""

from __future__ import annotations

from gatekit import require_service
from sillo import HttpContext, Router, json

from control.container import control_of
from control.observe.common import minutes_param
from control.observe.traces import service as traces


def register(r: Router) -> None:
    @r.get("/traces/failures", summary="Everything that failed, newest first: requests, jobs, flows, webhooks, mail")
    async def trace_failures(ctx: HttpContext):
        require_service(ctx)
        await control_of(ctx).observe.requests.drain()
        q = ctx.query_params
        try:
            limit = int(q.get("limit", 100))
        except ValueError:
            return json({"error": "invalid", "message": "limit is a whole number"}, status_code=400)
        services = [s.strip() for s in (q.get("service") or "").split(",") if s.strip()] or None
        return await traces.failures(
            control_of(ctx), minutes=minutes_param(ctx), after=q.get("after") or None, services=services, query=q.get("q"), limit=limit,
        )  # fmt: skip

    @r.get("/traces/top", summary="The failures that repeat most in the window")
    async def trace_top(ctx: HttpContext):
        require_service(ctx)
        await control_of(ctx).observe.requests.drain()
        return {"data": await traces.top(control_of(ctx), minutes=minutes_param(ctx))}

    @r.get("/traces/{ref}", summary="One trace: a request id, or job:, flow:, event:, webhook: or mail: and an id")
    async def trace_one(ctx: HttpContext, ref: str):
        require_service(ctx)
        await control_of(ctx).observe.requests.drain()
        try:
            return await traces.trace(control_of(ctx), ref)
        except traces.TraceNotFound:
            return json({"error": "not_found", "message": f"nothing recorded for {ref!r}"}, status_code=404)
