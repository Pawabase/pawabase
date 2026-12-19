"""What Studio asks of the instance itself: request telemetry and the project's gateway usage."""

from __future__ import annotations

from datetime import UTC, datetime

from gatekit import require_service
from sillo import HttpContext, Router

from nesto.container import nesto_of
from nesto.observe.requests.ingest import REQUESTS_METRIC
from nesto.observe.requests.models import MetricCounter, RequestLog


def register_internal(r: Router) -> None:
    @r.get("/telemetry/{env}/requests", exclude_from_schema=True)
    async def telemetry_requests(ctx: HttpContext, env: str):
        require_service(ctx)
        limit = min(int(ctx.query_params.get("limit") or 100), 1000)
        rows = await RequestLog.filter(env=env).limit(limit)
        return {
            "service": "nesto",
            "requests": [
                {
                    "at": row.started_at,
                    "method": row.method,
                    "path": row.path,
                    "status": row.status,
                    "duration_ms": row.duration_ms,
                    "request_id": row.request_id,
                }
                for row in rows
            ],
        }

    @r.get("/telemetry/{env}/summary", exclude_from_schema=True)
    async def telemetry_summary(ctx: HttpContext, env: str):
        require_service(ctx)
        telemetry = ctx.base_app.state.get("pawabase.telemetry")
        if telemetry is not None:
            return telemetry.summary()
        return {"service": "nesto", "env": env, "requests": await RequestLog.filter(env=env).count()}

    @r.get("/gateway/usage", exclude_from_schema=True)
    async def gateway_usage(ctx: HttpContext):
        require_service(ctx)
        n = nesto_of(ctx)
        start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        requests = 0
        for row in await MetricCounter.filter(window__gte=start, name=REQUESTS_METRIC):
            requests += int(row.count or 0)
        project_id = ctx.query_params.get("project")
        usage = {"requests": requests}
        if project_id:
            return {
                "project": {
                    "id": project_id,
                    "limits": {},
                    "limits_version": 0,
                    "usage": usage,
                }
            }
        return {"project": {"id": n.settings.project_ref, "usage": usage}, "requests": requests}
