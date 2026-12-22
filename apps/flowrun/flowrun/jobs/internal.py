"""Calls other services of the instance make to flowrun."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from gatekit import public
from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException
from tortoise.functions import Count

from flowrun.container import Flowrun
from flowrun.endpoints.models import RouteDef
from flowrun.flows.models import FlowRun
from flowrun.hooks.models import InboundHook, WebhookDelivery, WebhookEndpoint
from flowrun.jobs.base import PawabaseJob
from flowrun.jobs.models import FailedJobRecord, JobRun, WorkerHeartbeat
from flowrun.platform.http import SERVICE


class JobBody(BaseModel):
    kind: str
    payload: dict[str, Any] = Field(default_factory=dict)
    run_at: str | None = None
    dedupe_key: str | None = None
    callback: str


class CallbackJob(PawabaseJob):
    """A durable job another service asked for: POST the payload to *callback* until it answers 2xx."""

    queue = "default"
    tries = 8
    backoff = 5
    timeout = 60.0

    async def perform(self) -> Any:
        platform, _ = await self.runtime()
        callback = self.params["callback"]
        response = await platform.outbound.post(
            callback,
            json={"kind": self.params["kind"], "payload": self.params.get("payload") or {}, "attempt": self.attempt},
            headers={"apikey": platform.settings.service_key},
        )
        if response.status_code >= 300:
            raise RuntimeError(f"callback answered {response.status_code}")
        return {"status": response.status_code}


PATH_PARAM = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*(?::path)?\}")


def gateway_routes(routes: list[tuple[str, str]], upstream: str = "flowrun@file", middleware: str = "gateway@file") -> dict[str, Any]:
    """The gateway's routers for the custom routes: each ``(method, path)`` goes to flowrun on any ``/rest/vN`` version."""
    routers: dict[str, Any] = {}
    for method, path in routes:
        pattern = "".join(PATH_PARAM.sub("[^/]+", part) if "{" in part else re.escape(part) for part in re.split(r"(\{[^}]*\})", path))
        name = "custom-" + re.sub(r"[^a-z0-9]+", "-", f"{method}{path}".lower()).strip("-")
        routers[name] = {
            "rule": f"Method(`{method}`) && PathRegexp(`^/rest/v[0-9]+{pattern}$`)",
            "service": upstream,
            "middlewares": [middleware],
            "priority": 200,
        }
    return {"http": {"routers": routers}}


def register(r: Router, platform: Flowrun) -> None:
    @r.get("/gateway-routes", tags=["internal"], exclude_from_schema=True)
    @public
    async def custom_routes(ctx: HttpContext):
        """What the instance's gateway reads (on a timer) to know which ``/rest`` paths are custom routes and belong to flowrun, not tablo."""
        rows = await RouteDef.filter(enabled=True).values_list("method", "path")
        return gateway_routes([(m.upper(), p) for m, p in rows])

    @r.post("/jobs", auth=SERVICE, tags=["internal"], summary="Queue a durable job that calls back until it answers 2xx")
    async def enqueue(ctx: HttpContext, payload: JobBody):
        delay = 0.0
        if payload.run_at:
            try:
                when = datetime.fromisoformat(payload.run_at.replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="run_at must be an ISO 8601 timestamp") from exc
            delay = max(0.0, (when - datetime.now(UTC)).total_seconds())
        job_id = await platform.dispatch(
            CallbackJob, delay=delay, target=payload.kind, source="internal", dedupe_key=payload.dedupe_key,
            kind=payload.kind, payload=payload.payload, callback=payload.callback,
        )
        return {"job_id": job_id}

    @r.get("/hook-secrets", auth=SERVICE, tags=["internal"], summary="Signing secrets of webhooks and inbound hooks")
    async def hook_secrets(ctx: HttpContext):
        webhooks = {}
        for endpoint in await WebhookEndpoint.all():
            webhooks[endpoint.name] = platform.box.open(endpoint.secret_ciphertext)
        hooks = {}
        for hook in await InboundHook.all():
            if hook.secret_ciphertext:
                hooks[hook.slug] = platform.box.open(hook.secret_ciphertext)
        return {"webhooks": webhooks, "inbound_hooks": hooks}

    @r.get("/metrics/jobs", auth=SERVICE, tags=["internal"], summary="Job, flow and webhook numbers")
    async def job_metrics(ctx: HttpContext):
        minutes = max(1, min(int(ctx.query_params.get("minutes") or 60), 7 * 24 * 60))
        since = datetime.now(UTC) - timedelta(minutes=minutes)

        async def by_status(query: Any) -> dict[str, int]:
            rows = await query.annotate(n=Count("id")).group_by("status").values("status", "n")
            return {row["status"]: int(row["n"]) for row in rows}

        def rate(part: int, whole: int) -> float | None:
            return round(part / whole, 4) if whole else None

        jobs = JobRun.filter(created_at__gte=since)
        flows = FlowRun.filter(created_at__gte=since)
        hooks = WebhookDelivery.filter(created_at__gte=since)
        job_status, flow_status, hook_status = await by_status(jobs), await by_status(flows), await by_status(hooks)
        failing = await jobs.filter(status="failed").annotate(n=Count("id")).group_by("job").order_by("-n").limit(10).values("job", "n")
        workers = await WorkerHeartbeat.all()
        now = datetime.now(UTC)
        alive = [w for w in workers if w.last_seen and (now - w.last_seen.astimezone(UTC)).total_seconds() < 90]
        job_total = sum(job_status.values())
        month_start = datetime(now.year, now.month, 1, tzinfo=UTC)
        endpoint_rows = await hooks.annotate(n=Count("id")).group_by("endpoint__name", "status").values("endpoint__name", "status", "n")
        endpoints: dict[str, dict[str, int]] = {}
        for row in endpoint_rows:
            entry = endpoints.setdefault(row["endpoint__name"], {"total": 0, "failed": 0})
            entry["total"] += int(row["n"])
            entry["failed"] += int(row["n"]) if row["status"] in ("failed", "dead") else 0
        return {
            "window_minutes": minutes,
            "jobs": {
                "by_status": job_status,
                "total": job_total,
                "failure_rate": rate(job_status.get("failed", 0), job_total),
                "waiting_or_running": await JobRun.filter(status__in=["queued", "active", "retrying"]).count(),
                "top_failing": [{"job": row["job"], "count": int(row["n"])} for row in failing],
            },
            "failed_jobs_stored": await FailedJobRecord.all().count(),
            "flows": {
                "by_status": flow_status,
                "failure_rate": rate(flow_status.get("failed", 0), sum(flow_status.values())),
                "this_month": await FlowRun.filter(created_at__gte=month_start).count(),
            },
            "webhooks": {
                "by_status": hook_status,
                "failure_rate": rate(hook_status.get("failed", 0), sum(hook_status.values())),
                "by_endpoint": [{"endpoint": name, **counts} for name, counts in endpoints.items()],
            },
            "workers": {"alive": len(alive), "known": len(workers), "kinds": sorted({w.kind for w in alive})},
        }
