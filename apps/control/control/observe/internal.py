"""What backups's agent asks of observe: request numbers, this month's usage, and traces.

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

from control.container import control_of
from control.observe import feeds, mail
from control.observe.common import minutes_param
from control.observe.health.advisor import month
from control.observe.health.usage import _month_traffic
from control.observe.requests.models import RequestLog
from control.observe.traces import routes as trace_routes


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


async def request_metrics(minutes: int) -> dict[str, Any]:
    """Request counts, plus the routes and requests that failed most."""
    since = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()
    base = RequestLog.filter(started_at__gte=since)
    requests = await base.count()
    server = await base.filter(status__gte=500).count()
    client = await base.filter(status__gte=400, status__lt=500).count()
    average = (await base.annotate(avg=Avg("duration_ms")).values("avg") or [{"avg": None}])[0]["avg"]
    failing = (
        await base.filter(status__gte=500)
        .annotate(n=Count("id"))
        .group_by("route", "status")
        .order_by("-n")
        .limit(10)
        .values("route", "status", "n")
    )
    recent = (
        await base.filter(status__gte=500)
        .order_by("-id")
        .limit(10)
        .values("request_id", "method", "route", "status", "error", "started_at")
    )
    return {
        "requests": requests,
        "server_errors": server,
        "client_errors": client,
        "error_rate": _rate(server, requests),
        "avg_ms": round(average, 1) if average is not None else None,
        "top_failing_routes": [{"route": r["route"], "status": r["status"], "count": int(r["n"])} for r in failing],
        "recent": recent,
    }


async def usage_metrics(n) -> dict[str, Any]:
    """This month's billed counters."""
    period, start = month()
    requests, bandwidth = await _month_traffic(start)
    users = {row for row in await RequestLog.filter(started_at__gte=start.isoformat(), user__isnull=False).values_list("user", flat=True) if row}
    try:
        flow_runs = len(await feeds.rows(n, "flow_runs", since=start))
    except feeds.SourceDown:
        flow_runs = 0
    try:
        emails = (await mail.summary(n, start)).total
    except feeds.SourceDown:
        emails = 0
    try:
        answer = await feeds.ask(n, "realtime", "/internal/v1/realtime/usage", missing={})
        realtime_messages = int((answer or {}).get("realtime_messages") or (answer or {}).get("messages") or 0)
    except feeds.SourceDown:
        realtime_messages = 0
    try:
        stored = await feeds.ask(n, "storage_api", "/internal/v1/storage/usage", missing={"bytes": 0})
        file_bytes = int((stored or {}).get("bytes") or 0)
    except feeds.SourceDown:
        file_bytes = 0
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
        await control_of(ctx).observe.fresh()
        return await request_metrics(minutes_param(ctx))

    @r.get("/metrics/usage", summary="This month's installation-wide usage")
    async def metrics_usage(ctx: HttpContext):
        require_service(ctx)
        await control_of(ctx).observe.fresh()
        return await usage_metrics(control_of(ctx))

    trace_routes.register(r)
