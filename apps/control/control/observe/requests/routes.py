"""The request history over the management API: requests, one request's trace, routes, bandwidth, countries, errors and counters."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from gatekit import manage
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException
from tortoise.expressions import Q

from control.container import control_of
from control.observe import feeds
from control.observe.common import dump, minutes_param, page_params
from control.observe.requests import areas, route_stats
from control.observe.requests import bandwidth as bandwidth_report
from control.observe.requests import countries as country_report
from control.observe.requests.models import MetricCounter, RequestLog


async def opened(ctx: HttpContext) -> None:
    """The first lines of every handler here: the key may manage *env*, it exists, and the newest requests are in."""
    manage(ctx)
    n = control_of(ctx)
    await n.observe.requests.drain()


def register(r: Router) -> None:
    base = ""

    @r.get(f"{base}/requests", tags=["observability"], summary="Persisted request history with correlation ids")
    async def requests(ctx: HttpContext):
        await opened(ctx)
        limit, offset = page_params(ctx)
        query = RequestLog.all()
        if ctx.query_params.get("request_id"):
            query = query.filter(request_id=ctx.query_params["request_id"])
        if ctx.query_params.get("method"):
            query = query.filter(method=ctx.query_params["method"].upper())
        if ctx.query_params.get("status"):
            status = ctx.query_params["status"]
            if status.endswith("xx") and status[0].isdigit():
                lower = int(status[0]) * 100
                query = query.filter(status__gte=lower, status__lt=lower + 100)
            elif status.isdigit():
                query = query.filter(status=int(status))
        if ctx.query_params.get("search"):
            query = query.filter(path__icontains=ctx.query_params["search"])
        if ctx.query_params.get("app") == "1":  # what the project's own apps asked for: not Studio at work
            query = query.exclude(Q(path__startswith="/studio/") | Q(path__startswith="/internal/") | Q(path__startswith="/platform/") | Q(path__contains="/manage/"))
        if ctx.query_params.get("country"):
            query = query.filter(country=ctx.query_params["country"].upper()[:2])
        area = ctx.query_params.get("area") or ctx.query_params.get("service")
        if area:
            starts = areas.prefixes(area.lower())
            if not starts:
                raise HTTPException(status_code=400, detail=f"unknown area {area!r}; one of {', '.join(areas.names())}")
            # Matched by path prefix in the database (``/auth/v1`` itself counts as well as ``/auth/v1/...``).
            within = Q(path__startswith=starts[0]) | Q(path=starts[0].rstrip("/"))
            for prefix in starts[1:]:
                within |= Q(path__startswith=prefix) | Q(path=prefix.rstrip("/"))
            query = query.filter(within)
        if ctx.query_params.get("minutes"):
            try:
                minutes = max(1, min(int(ctx.query_params["minutes"]), 43200))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail="minutes must be an integer") from exc
            query = query.filter(started_at__gte=(datetime.now(UTC) - timedelta(minutes=minutes)).isoformat())
        rows = await query.order_by("-id").offset(offset).limit(limit)
        return {"data": [{**dump(row), "area": areas.area_of(row.path)} for row in rows]}

    @r.get(f"{base}/requests/{{request_id}}", tags=["observability"], summary="One correlated request with flows, events and user logs")
    async def request_trace(ctx: HttpContext, request_id: str):
        await opened(ctx)
        n = control_of(ctx)
        down: set[str] = set()
        request_rows = await RequestLog.filter(request_id=request_id).order_by("id")
        runs = await feeds.in_full(n, await feeds.or_empty(feeds.rows(n, "flow_runs", request_id=request_id), down))
        runs.sort(key=lambda run: run.created_at or datetime.min.replace(tzinfo=UTC))
        events = await feeds.or_empty(feeds.rows(n, "events", request_id=request_id), down)
        events.reverse()
        jobs = await feeds.or_empty(feeds.rows(n, "jobs", request_id=request_id), down)
        jobs.reverse()
        if not (request_rows or runs or events or jobs):
            raise HTTPException(status_code=404, detail="no such request trace")
        logs: list[dict[str, Any]] = []
        seen: set[Any] = set()

        def add_log(entry: Any, source: str, **extra: Any) -> None:
            item = dict(entry) if isinstance(entry, dict) else {"message": str(entry)}
            item.setdefault("request_id", request_id)
            item.update({k: v for k, v in extra.items() if v is not None})
            item["source"] = source
            stamp = (item.get("timestamp") or item.get("at"), item.get("level"), item.get("message"))
            if stamp in seen:  # a flow's own log is also noted on the request it ran in
                return
            seen.add(stamp)
            logs.append(item)

        for row in request_rows:
            for entry in (row.notes or {}).get("logs", []):
                add_log(entry, "request")
        for run in runs:
            for entry in run.logs or []:
                add_log(entry, f"flow:{run.flow}", flow=run.flow, run_id=run.id)
        logs.sort(key=lambda item: str(item.get("timestamp") or item.get("at") or ""))
        spans = []
        for row in request_rows:
            for item in (row.notes or {}).get("spans", []):
                spans.append({**item, "service": row.service})
        db = [item for item in spans if item.get("kind") == "db"]
        failed_spans = [item for item in spans if item.get("status") == "error"]
        primary = request_rows[0] if request_rows else None
        return {
            "request_id": request_id,
            "requests": [dump(row) for row in request_rows],
            "spans": spans,
            "flow_runs": [run.dump() for run in runs],
            "events": [event.dump() for event in events],
            "jobs": [job.dump() for job in jobs],
            "logs": logs,
            "error": primary.error if primary else None,
            "traceback": (primary.notes or {}).get("traceback") if primary else None,
            "unavailable": sorted(down),
            "summary": {
                "services": sorted({row.service for row in request_rows}),
                "duration_ms": round(sum(row.duration_ms for row in request_rows), 3),
                "flows": len(runs),
                "events": len(events),
                "jobs": len(jobs),
                "logs": len(logs),
                "spans": len(spans),
                "db_queries": len(db),
                "db_ms": round(sum(item.get("duration_ms", 0) for item in db if item.get("parent") is None), 3),
                "slowest_span": max(spans, key=lambda item: item.get("duration_ms", 0), default=None),
                "failed_spans": len(failed_spans),
                "failed": any(row.status >= 500 for row in request_rows) or any(run.status == "failed" for run in runs),
            },
        }

    @r.get(f"{base}/observability/routes", tags=["observability"], summary="Routes ranked by failures, error rate, latency, traffic or time spent")
    async def route_ranking(ctx: HttpContext):
        await opened(ctx)
        try:
            limit = max(1, min(int(ctx.query_params.get("limit", 50)), 200))
        except ValueError:
            raise HTTPException(status_code=422, detail="limit must be a whole number") from None
        return await route_stats.routes_for(minutes=minutes_param(ctx), sort=ctx.query_params.get("sort", "errors"), limit=limit)

    @r.get(
        f"{base}/observability/bandwidth", tags=["observability"],
        summary="Bytes received and sent over a window, and the endpoints, callers and requests that moved the most",
    )  # fmt: skip
    async def bandwidth(ctx: HttpContext):
        await opened(ctx)
        return await bandwidth_report.report(minutes_param(ctx))

    @r.get(f"{base}/observability/countries", tags=["observability"], summary="Requests per country over a window, for the map of where traffic comes from")
    async def countries(ctx: HttpContext):
        await opened(ctx)
        return await country_report.report(minutes_param(ctx), located=control_of(ctx).observe.locator.enabled)

    @r.get(f"{base}/observability/routes/detail", tags=["observability"], summary="One route: timeline, statuses, errors, slowest requests, time by step kind")
    async def route_detail(ctx: HttpContext):
        await opened(ctx)
        method, route = ctx.query_params.get("method"), ctx.query_params.get("route")
        if not method or not route:
            raise HTTPException(status_code=422, detail="method and route are required")
        return await route_stats.route_detail_for(method, route, minutes=minutes_param(ctx))

    @r.get(f"{base}/observability/errors", tags=["observability"], summary="Failures grouped by what went wrong and where")
    async def error_groups(ctx: HttpContext):
        await opened(ctx)
        return await route_stats.errors_for(minutes=minutes_param(ctx))

    @r.get(f"{base}/metrics", tags=["observability"], summary="Counters per minute")
    async def metrics(ctx: HttpContext):
        await opened(ctx)
        minutes = max(1, min(int(ctx.query_params.get("minutes", 60)), 7 * 24 * 60))
        since = datetime.now(UTC) - timedelta(minutes=minutes)
        query = MetricCounter.filter(window__gte=since)
        if ctx.query_params.get("name"):
            query = query.filter(name=ctx.query_params["name"])
        rows = await query.order_by("window")
        return {"data": [{"name": r.name, "tags": r.tags, "window": r.window.isoformat(), "value": r.value, "count": r.count} for r in rows]}
