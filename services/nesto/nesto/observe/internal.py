"""What tendo's agent asks of observe: request numbers, this month's usage, and traces.

    GET /internal/v1/metrics/requests?minutes=&env=
    GET /internal/v1/metrics/usage
    GET /internal/v1/traces/failures | /traces/top | /traces/{ref}
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from gatekit import require_service
from sillo import HttpContext, Router
from tortoise.functions import Avg, Count

from nesto.container import nesto_of
from nesto.delivery.mail.models import MailLog
from nesto.observe import feeds, registry
from nesto.observe.common import minutes_param
from nesto.observe.health.advisor import month
from nesto.observe.health.usage import _month_traffic
from nesto.observe.requests.models import RequestLog
from nesto.observe.traces import routes as trace_routes


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


async def request_metrics(minutes: int, *, env: str | None = None) -> dict[str, Any]:
    """Per-environment request counts, plus the routes and requests that failed most."""
    since = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()
    base = RequestLog.filter(started_at__gte=since)
    if env:
        base = base.filter(env=env)
    totals = {row["env"]: int(row["n"]) for row in await base.annotate(n=Count("id")).group_by("env").values("env", "n")}
    server = {row["env"]: int(row["n"]) for row in await base.filter(status__gte=500).annotate(n=Count("id")).group_by("env").values("env", "n")}
    client = {
        row["env"]: int(row["n"])
        for row in await base.filter(status__gte=400, status__lt=500).annotate(n=Count("id")).group_by("env").values("env", "n")
    }
    latency = {row["env"]: row["avg"] for row in await base.annotate(avg=Avg("duration_ms")).group_by("env").values("env", "avg")}
    environments = {
        name: {
            "requests": n,
            "server_errors": server.get(name, 0),
            "client_errors": client.get(name, 0),
            "error_rate": _rate(server.get(name, 0), n),
            "avg_ms": round(latency[name], 1) if latency.get(name) is not None else None,
        }
        for name, n in totals.items()
    }
    failing = (
        await base.filter(status__gte=500)
        .annotate(n=Count("id"))
        .group_by("env", "route", "status")
        .order_by("-n")
        .limit(10)
        .values("env", "route", "status", "n")
    )
    recent = (
        await base.filter(status__gte=500)
        .order_by("-id")
        .limit(10)
        .values("request_id", "env", "method", "route", "status", "error", "started_at")
    )
    return {
        "environments": environments,
        "top_failing_routes": [{"env": r["env"], "route": r["route"], "status": r["status"], "count": int(r["n"])} for r in failing],
        "recent": recent,
    }


async def usage_metrics(n) -> dict[str, Any]:
    """This month's billed counters across every environment of the instance."""
    period, start = month()
    names = list(await registry.environments(n))
    requests = bandwidth = 0
    for env in names:
        used, sent = await _month_traffic(env, start)
        requests += used
        bandwidth += sent
    users = {row for row in await RequestLog.filter(started_at__gte=start.isoformat(), user__isnull=False).values_list("user", flat=True) if row}
    flow_runs = 0
    for env in names:
        try:
            flow_runs += len(await feeds.rows(n, env, "flow_runs", since=start))
        except feeds.SourceDown:
            continue
    emails = await MailLog.filter(created_at__gte=start).count()
    realtime_messages = 0
    try:
        answer = await feeds.ask(n, "pingr", "/internal/v1/realtime/usage", env=names[0] if names else "", missing={})
        realtime_messages = int((answer or {}).get("realtime_messages") or (answer or {}).get("messages") or 0)
    except feeds.SourceDown:
        realtime_messages = 0
    file_bytes = 0
    for env in names:
        try:
            stored = await feeds.ask(n, "binx", "/internal/v1/storage/usage", env=env, missing={"bytes": 0})
            file_bytes += int((stored or {}).get("bytes") or 0)
        except feeds.SourceDown:
            continue
    return {
        "period": period,
        "requests": requests,
        "bandwidth_bytes": bandwidth,
        "users": len(users),
        "flow_runs": flow_runs,
        "emails": emails,
        "realtime_messages": realtime_messages,
        "file_bytes": file_bytes,
        "builder_extra": 0,
    }


def register(r: Router) -> None:
    """Hang observe's internal routes on the instance's one ``/internal/v1`` router."""

    @r.get("/metrics/requests", summary="Request counts, error rates and failing routes")
    async def metrics_requests(ctx: HttpContext):
        require_service(ctx)
        await nesto_of(ctx).observe.fresh()
        env = ctx.query_params.get("env") or None
        return await request_metrics(minutes_param(ctx), env=env)

    @r.get("/metrics/usage", summary="This month's installation-wide usage")
    async def metrics_usage(ctx: HttpContext):
        require_service(ctx)
        await nesto_of(ctx).observe.fresh()
        return await usage_metrics(nesto_of(ctx))

    trace_routes.register(r)
