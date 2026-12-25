"""Metrics, logs, alarms, the advisor, system health, capacity, plan usage and service health."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Literal

from gatekit import manage, require_service
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from control.container import control_of
from control.observe import registry
from control.observe.common import audit, dump
from control.observe.health import alarms, insights
from control.observe.health.advisor import advise
from control.observe.health.capacity import report as capacity_report
from control.observe.health.models import AlarmEvent, AlarmRule
from control.observe.health.service_metrics import service_health
from control.observe.health.system_health import mail_report, system_report
from control.observe.health.usage import usage_report


class AlarmBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    metric: str
    comparison: Literal["gt", "gte", "lt", "lte"] = "gt"
    threshold: float
    window_minutes: int = Field(default=5, ge=1, le=1440)
    breaches_needed: int = Field(default=1, ge=1, le=60)
    recipients: list[str] = Field(default_factory=list, max_length=20)
    enabled: bool = True
    renotify_minutes: int = Field(default=0, ge=0, le=10080)


class AlarmPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = None
    metric: str | None = None
    comparison: Literal["gt", "gte", "lt", "lte"] | None = None
    threshold: float | None = None
    window_minutes: int | None = Field(default=None, ge=1, le=1440)
    breaches_needed: int | None = Field(default=None, ge=1, le=60)
    recipients: list[str] | None = Field(default=None, max_length=20)
    enabled: bool | None = None
    renotify_minutes: int | None = Field(default=None, ge=0, le=10080)
    #: Silence notifications for this many minutes; 0 un-mutes.
    mute_minutes: int | None = Field(default=None, ge=0, le=43200)


async def opened(ctx: HttpContext) -> None:
    manage(ctx)
    n = control_of(ctx)
    await n.observe.fresh()


def register(r: Router) -> None:
    base = ""

    def check_metric(name: str) -> None:
        if name not in insights.METRICS:
            raise HTTPException(status_code=422, detail=f"metric is one of {', '.join(insights.METRICS)}")

    @r.get(f"{base}/metric-catalog", tags=["observability"], summary="The metrics you can chart or alarm on")
    async def catalog(ctx: HttpContext):
        manage(ctx)
        return {"data": [{"name": name, **spec} for name, spec in insights.METRICS.items()]}

    @r.get(f"{base}/metric-series", tags=["observability"], summary="One metric over time")
    async def metric(ctx: HttpContext):
        await opened(ctx)
        q = ctx.query_params
        name = q.get("metric", "requests")
        check_metric(name)
        minutes = max(5, min(int(q.get("minutes", 60)), 20160))
        period = max(1, min(int(q.get("period", max(1, minutes // 60))), 1440))
        result = await insights.series(control_of(ctx), name, minutes, period)
        if q.get("compare") == "previous" and not result["instant"]:
            before = await insights.series(control_of(ctx), name, minutes * 2, period)
            half = len(before["points"]) // 2
            result["previous"] = before["points"][:half]
        return result

    @r.get(f"{base}/logs", tags=["observability"], summary="Search application and access logs")
    async def logs(ctx: HttpContext):
        await opened(ctx)
        q = ctx.query_params
        minutes = max(1, min(int(q.get("minutes", 60)), 20160))
        limit = max(1, min(int(q.get("limit", 200)), 1000))
        after = None
        if q.get("after"):
            try:
                after = datetime.fromisoformat(q["after"].replace("Z", "+00:00"))
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="after must be an ISO 8601 time") from exc
        return await insights.search_logs(control_of(ctx), minutes, q.get("q", ""), limit, after=after)

    @r.get(f"{base}/alarms", tags=["alarms"], summary="Alarm rules and their state")
    async def list_alarms(ctx: HttpContext):
        await opened(ctx)
        return {"data": [alarms.public(rule) for rule in await AlarmRule.all()]}

    @r.post(f"{base}/alarms", tags=["alarms"], request_model=AlarmBody, summary="Create an alarm")
    async def create_alarm(ctx: HttpContext, payload: AlarmBody):
        await opened(ctx)
        check_metric(payload.metric)
        if await AlarmRule.filter(name=payload.name).exists():
            raise HTTPException(status_code=409, detail="an alarm with that name exists")
        rule = await AlarmRule.create(**payload.model_dump())
        await audit(ctx, "alarm.created", target=rule.name)
        return created(alarms.public(rule))

    @r.patch(f"{base}/alarms/{{alarm_id}}", tags=["alarms"], request_model=AlarmPatch, summary="Change an alarm")
    async def update_alarm(ctx: HttpContext, alarm_id: str, payload: AlarmPatch):
        manage(ctx)
        rule = await AlarmRule.get_or_none(id=alarm_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="no such alarm")
        changes = payload.model_dump(exclude_unset=True)
        if "metric" in changes:
            check_metric(changes["metric"])
        mute = changes.pop("mute_minutes", None)
        for key, value in changes.items():
            setattr(rule, key, value)
        if mute is not None:
            rule.muted_until = datetime.now(UTC) + timedelta(minutes=mute) if mute else None
        if changes.keys() & {"metric", "comparison", "threshold", "window_minutes", "breaches_needed"}:
            rule.breach_count = 0
        await rule.save()
        await audit(ctx, "alarm.updated", target=rule.name)
        return alarms.public(rule)

    @r.delete(f"{base}/alarms/{{alarm_id}}", tags=["alarms"], summary="Delete an alarm")
    async def delete_alarm(ctx: HttpContext, alarm_id: str):
        manage(ctx)
        rule = await AlarmRule.get_or_none(id=alarm_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="no such alarm")
        await rule.delete()
        await audit(ctx, "alarm.deleted", target=rule.name)
        return no_content()

    @r.post(f"{base}/alarms/{{alarm_id}}/check", tags=["alarms"], summary="Check an alarm now")
    async def check_alarm(ctx: HttpContext, alarm_id: str):
        await opened(ctx)
        rule = await AlarmRule.get_or_none(id=alarm_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="no such alarm")
        event = await alarms.evaluate(control_of(ctx), rule)
        return {"alarm": alarms.public(rule), "changed": dump(event) if event else None}

    @r.post(f"{base}/alarms/{{alarm_id}}/test", tags=["alarms"], summary="Send the alarm's recipients a test email")
    async def test_alarm(ctx: HttpContext, alarm_id: str):
        manage(ctx)
        rule = await AlarmRule.get_or_none(id=alarm_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="no such alarm")
        sent, why = await alarms.notify(control_of(ctx), rule, "alarm", rule.last_value)
        return {"sent": sent, "error": why}

    @r.get(f"{base}/alarms/{{alarm_id}}/events", tags=["alarms"], summary="An alarm's history")
    async def alarm_events(ctx: HttpContext, alarm_id: str):
        manage(ctx)
        rule = await AlarmRule.get_or_none(id=alarm_id)
        if rule is None:
            raise HTTPException(status_code=404, detail="no such alarm")
        rows = await AlarmEvent.filter(rule=rule).order_by("-id").limit(100)
        return {"data": [dump(row) for row in rows]}

    @r.get(f"{base}/alarm-events", tags=["alarms"], summary="Recent alarm changes across the environment")
    async def environment_alarm_events(ctx: HttpContext):
        await opened(ctx)
        rows = await AlarmEvent.all().order_by("-id").limit(100).prefetch_related("rule")
        return {"data": [{**dump(row), "alarm": row.rule.name} for row in rows]}

    @r.get(f"{base}/advisor", tags=["observability"], summary="What needs the application owner's attention: failing requests and work, and limits close to full")
    async def advisor(ctx: HttpContext):
        await opened(ctx)
        try:
            minutes = max(5, min(int(ctx.query_params.get("minutes", 60)), 1440))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="minutes must be an integer") from exc
        return await advise(control_of(ctx), minutes)

    @r.get(f"{base}/observability/system", tags=["observability"], summary="Queues, workers, schedules, flows, events, webhooks and mail over a window")
    async def system(ctx: HttpContext):
        await opened(ctx)
        try:
            minutes = max(5, min(int(ctx.query_params.get("minutes", 60)), 43200))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="minutes must be an integer") from exc
        if ctx.query_params.get("only") == "mail":  # its page needs nothing else, and the rest is slow after a busy day
            return await mail_report(minutes)
        return await system_report(control_of(ctx), minutes)

    @r.get("/capacity", tags=["runtime"], summary="What this deployment is using: process memory, and per environment its database, storage and keys")
    async def capacity(ctx: HttpContext):
        require_service(ctx)
        return await capacity_report(control_of(ctx))

    @r.get(f"{base}/plan-usage", tags=["usage"], summary="The project's plan limits and how much of each is used")
    async def plan_usage(ctx: HttpContext):
        await opened(ctx)
        row = await registry.project(control_of(ctx))
        return {"project_id": (row.get("settings") or {}).get("project_id"), "data": await usage_report(control_of(ctx))}

    @r.get(f"{base}/service-health", tags=["observability"], summary="Every background service's health, in one shape")
    async def env_service_health(ctx: HttpContext):
        await opened(ctx)
        minutes = max(1, min(int(ctx.query_params.get("minutes") or 60), 7 * 24 * 60))
        return {"minutes": minutes, "data": await service_health(control_of(ctx), minutes)}
