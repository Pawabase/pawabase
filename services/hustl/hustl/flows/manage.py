"""Flows, events, webhooks and schedules: running and inspecting them."""

from __future__ import annotations

import fnmatch
import secrets as token_source
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from gatekit import policy_auth
from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from hustl.container import Hustl
from hustl.events.envelope import PlatformEvent
from hustl.events.models import EventLog
from hustl.events.processor import flow_event_entries
from hustl.flows import FlowError, default_registry, validate_flow
from hustl.flows.execution import NotFound, run_flow
from hustl.flows.models import FlowRun
from hustl.hooks import inbound
from hustl.hooks.models import (
    InboundCall,
    InboundHook,
    WebhookDelivery,
    WebhookEndpoint,
)
from hustl.jobs.environments import PurgeEnvironmentJob
from hustl.jobs.events import ProcessEventJob
from hustl.jobs.flows import RunFlowJob
from hustl.jobs.mail import SendMailJob
from hustl.jobs.models import JobRun
from hustl.jobs.webhooks import DeliverWebhookJob
from hustl.platform.http import (
    MANAGE,
    MANAGE_KEYS_OUTSIDE_ENV,
    audit,
    changed,
    dump,
    page_params,
)
from hustl.schedules.models import Schedule, ScheduleRun
from hustl.schedules.scheduler import PlatformScheduler


class RunBody(BaseModel):
    input: Any = None
    entry: str | None = Field(default=None, description="Trigger node to start from")
    as_user: dict[str, Any] | None = Field(default=None, description="Run as if this auth context called it")


class BulkRedeliver(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=500)
    status: Literal["failed", "retrying", "delivered", "pending"] = "failed"
    endpoint: str | None = None
    event: str | None = None
    since_minutes: int | None = Field(default=None, ge=1, le=60 * 24 * 90)
    limit: int = Field(default=100, ge=1, le=500)
    dry_run: bool = False


class EmitBody(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    payload: Any = None


def _caller_auth(ctx: HttpContext) -> dict[str, Any]:
    return policy_auth(ctx.scope.get("user"))


def register(r: Router, platform: Hustl) -> None:
    base = "/envs/{env}"

    @r.get("/retry-policies", auth=MANAGE_KEYS_OUTSIDE_ENV, tags=["jobs"], summary="How each kind of background work is retried")
    async def retry_policies(ctx: HttpContext):
        kinds = (ProcessEventJob, RunFlowJob, DeliverWebhookJob, SendMailJob, PurgeEnvironmentJob)
        return {"data": [{"job": kind.__name__, "queue": kind.queue, **kind.policy().describe()} for kind in kinds]}

    @r.get("/blocks", auth=MANAGE_KEYS_OUTSIDE_ENV, tags=["flows"], summary="The block catalogue")
    async def blocks(ctx: HttpContext):
        catalogue = default_registry().catalogue()
        return {"count": len(catalogue), "data": catalogue}

    @r.post("/flows/validate", auth=MANAGE_KEYS_OUTSIDE_ENV, tags=["flows"], summary="Check a flow definition without saving it")
    async def validate(ctx: HttpContext):
        definition = await ctx.json
        return {"problems": validate_flow(definition or {})}

    @r.post(f"{base}/flows/{{name}}/run", auth=MANAGE, tags=["flows"], request_model=RunBody, summary="Run a flow now and return its trace")
    async def run_now(ctx: HttpContext, env: str, name: str, payload: RunBody):
        state = await platform.state(env)
        auth = payload.as_user or {"authenticated": False, "kind": "service"}
        request_id = getattr(ctx.state, "request_id", None)
        try:
            run = await run_flow(
                platform, state, name, payload.input, trigger="manual", auth=auth,
                credential={"is_service": payload.as_user is None, "role": "service"}, request_id=request_id, entry=payload.entry,
            )
        except NotFound as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except FlowError as exc:
            record = await FlowRun.filter(env=env, flow=name).order_by("-created_at").first()
            return {
                "status": "failed", "error": exc.message, "code": exc.code, "node": exc.node,
                "run_id": record.id if record else None, "trace": record.trace if record else [], "logs": record.logs if record else [],
            }
        await audit(ctx, "flow.run", env=env, target=name)
        response = (
            {"status": run.response.status, "body": run.response.body, "headers": run.response.headers} if run.response else None
        )
        return {"status": "succeeded", "run_id": run.id, "result": run.result(), "response": response, "trace": run.trace(), "logs": run.logs}

    @r.get(f"{base}/flow-runs", auth=MANAGE, tags=["flows"], summary="Recent flow runs")
    async def flow_runs(ctx: HttpContext, env: str):
        limit, offset = page_params(ctx)
        query = FlowRun.filter(env=env)
        if ctx.query_params.get("flow"):
            query = query.filter(flow=ctx.query_params["flow"])
        if ctx.query_params.get("status"):
            query = query.filter(status=ctx.query_params["status"])
        runs = await query.order_by("-created_at").offset(offset).limit(limit)
        return {"data": [dump(run, exclude=("trace", "logs")) for run in runs]}

    @r.get(f"{base}/flow-runs/{{run_id}}", auth=MANAGE, tags=["flows"], summary="One flow run with its trace")
    async def flow_run(ctx: HttpContext, env: str, run_id: str):
        run = await FlowRun.get_or_none(id=run_id, env=env)
        if run is None:
            raise HTTPException(status_code=404, detail="no such run")
        return dump(run)

    @r.get(f"{base}/events", auth=MANAGE, tags=["events"], summary="Recent events and their consumers")
    async def events(ctx: HttpContext, env: str):
        limit, offset = page_params(ctx)
        query = EventLog.filter(env=env)
        if ctx.query_params.get("name"):
            query = query.filter(name=ctx.query_params["name"])
        if ctx.query_params.get("source"):
            query = query.filter(source=ctx.query_params["source"])
        return {"data": [dump(e) for e in await query.order_by("-id").offset(offset).limit(limit)]}

    @r.get(f"{base}/events/{{event_id}}", auth=MANAGE, tags=["events"], summary="One event")
    async def event(ctx: HttpContext, env: str, event_id: str):
        found = await EventLog.get_or_none(event_id=event_id, env=env)
        if found is None:
            raise HTTPException(status_code=404, detail="no such event")
        return dump(found)

    @r.post(f"{base}/events", auth=MANAGE, tags=["events"], request_model=EmitBody, summary="Publish an event (for testing consumers)")
    async def emit(ctx: HttpContext, env: str, payload: EmitBody):
        state = await platform.state(env)
        event_id = await platform.emit(state, payload.name, payload.payload, actor="studio")
        await audit(ctx, "event.emitted", env=env, target=payload.name)
        return {"event_id": event_id}

    @r.get(f"{base}/events-graph", auth=MANAGE, tags=["events"], summary="Where events come from and what consumes them")
    async def events_graph(ctx: HttpContext, env: str):
        state = await platform.state(env)
        producers: dict[str, set[str]] = {}

        def produce(name: str, source: str) -> None:
            producers.setdefault(name, set()).add(source)

        for resource in state.resources.values():
            if resource.get("events"):
                for change in ("created", "updated", "deleted"):
                    produce(f"{resource['name']}.{change}", f"resource:{resource['name']}")
        for flow in state.flows.values():
            for node in flow.definition.get("nodes", []):
                data = node.get("data") or {}
                if data.get("block") == "event.emit" and (data.get("config") or {}).get("event"):
                    produce(data["config"]["event"], f"flow:{flow.name}")
        for hook in state.inbound_hooks.values():
            if hook.target_type == "event":
                produce(hook.target, f"inbound-hook:{hook.slug}")
        for schedule in state.schedules:
            if schedule.target_type == "event":
                produce(schedule.target, f"schedule:{schedule.name}")
        for name in (
            "user.created", "user.signed_in", "user.verified", "user.deleted", "user.password_reset",
            "session.revoked", "organization.created", "invitation.accepted",
        ):
            produce(name, "service:akountz")
        for name in ("file.uploaded", "file.deleted"):
            produce(name, "service:storage")
        seen = await EventLog.filter(env=env).order_by("name").distinct().values_list("name", "source")
        for name, source in seen:
            produce(name, f"service:{source}")

        edges = []
        for name, sources in sorted(producers.items()):
            consumers = []
            for subscription in state.subscriptions:
                if fnmatch.fnmatchcase(name, subscription.event):
                    consumers.append({"type": subscription.target_type, "target": subscription.target, "via": f"subscription:{subscription.name}"})
            for flow_name, node in flow_event_entries(state, PlatformEvent(name=name, env=env)):
                consumers.append({"type": "flow", "target": flow_name, "via": f"trigger:{node}"})
            for endpoint in state.webhooks:
                if any(fnmatch.fnmatchcase(name, pattern) for pattern in endpoint.events or ["*"]):
                    consumers.append({"type": "webhook", "target": endpoint.name, "via": endpoint.url})
            edges.append({"event": name, "producers": sorted(sources), "consumers": consumers})
        return {"data": edges}

    @r.get(f"{base}/webhook-deliveries", auth=MANAGE, tags=["webhooks"], summary="Outbound delivery history")
    async def deliveries(ctx: HttpContext, env: str):
        await platform.state(env)
        limit, offset = page_params(ctx)
        query = WebhookDelivery.filter(endpoint__env=env)
        if ctx.query_params.get("endpoint"):
            query = query.filter(endpoint__name=ctx.query_params["endpoint"])
        if ctx.query_params.get("status"):
            query = query.filter(status=ctx.query_params["status"])
        rows = await query.prefetch_related("endpoint").order_by("-id").offset(offset).limit(limit)
        return {"data": [{**dump(row), "endpoint": row.endpoint.name} for row in rows]}

    async def deliver_again(env: str, delivery: WebhookDelivery, source: str) -> tuple[str, str]:
        copy = await WebhookDelivery.create(
            endpoint=delivery.endpoint, event_id=delivery.event_id, event=delivery.event, payload=delivery.payload, status="pending",
        )
        job_id = await platform.dispatch(
            DeliverWebhookJob, env=env, target=delivery.endpoint.name, source=source, delivery_id=copy.id, max_attempts=delivery.endpoint.max_attempts,
        )
        return copy.id, job_id

    @r.post(f"{base}/webhook-deliveries/{{delivery_id}}/redeliver", auth=MANAGE, tags=["webhooks"], summary="Deliver again")
    async def redeliver(ctx: HttpContext, env: str, delivery_id: str):
        delivery_id = delivery_id.upper()
        await platform.state(env)
        delivery = await WebhookDelivery.filter(id=delivery_id, endpoint__env=env).prefetch_related("endpoint").first()
        if delivery is None:
            raise HTTPException(status_code=404, detail="no such delivery")
        copy_id, job_id = await deliver_again(env, delivery, "studio")
        await audit(ctx, "webhook.redelivered", env=env, target=delivery_id, details={"copy": copy_id})
        return {"delivery_id": copy_id, "job_id": job_id}

    @r.post(f"{base}/webhook-deliveries/redeliver", auth=MANAGE, tags=["webhooks"], request_model=BulkRedeliver, summary="Deliver many deliveries again")
    async def redeliver_many(ctx: HttpContext, env: str, payload: BulkRedeliver):
        await platform.state(env)
        query = WebhookDelivery.filter(endpoint__env=env)
        if payload.ids:
            query = query.filter(id__in=[i.upper() for i in payload.ids])
        else:
            query = query.filter(status=payload.status)
            if payload.endpoint:
                query = query.filter(endpoint__name=payload.endpoint)
            if payload.event:
                query = query.filter(event=payload.event)
            if payload.since_minutes:
                query = query.filter(created_at__gte=datetime.now(UTC) - timedelta(minutes=payload.since_minutes))
        matched = await query.prefetch_related("endpoint").order_by("id").limit(payload.limit)
        if payload.dry_run:
            return {"matched": len(matched), "queued": 0, "dry_run": True}
        queued = [await deliver_again(env, delivery, "bulk") for delivery in matched]
        if queued:
            await audit(ctx, "webhook.bulk_redelivered", env=env, target="deliveries", details={"count": len(queued), "filter": payload.model_dump(exclude={"ids"})})
        return {"matched": len(matched), "queued": len(queued), "deliveries": [copy_id for copy_id, _ in queued], "dry_run": False}

    @r.post(f"{base}/webhooks/{{name}}/test", auth=MANAGE, tags=["webhooks"], summary="Send a test event to one endpoint")
    async def test_webhook(ctx: HttpContext, env: str, name: str):
        await platform.state(env)
        endpoint = await WebhookEndpoint.get_or_none(env=env, name=name)
        if endpoint is None:
            raise HTTPException(status_code=404, detail="no such webhook")
        delivery = await WebhookDelivery.create(
            endpoint=endpoint, event_id=f"test-{endpoint.id}", event="pawabase.test",
            payload={"message": "Test delivery from Pawabase Studio"}, status="pending",
        )
        job_id = await platform.dispatch(DeliverWebhookJob, env=env, target=name, source="studio", delivery_id=delivery.id, max_attempts=1)
        return {"delivery_id": delivery.id, "job_id": job_id}

    @r.get(f"{base}/inbound-hooks/{{slug}}/url", auth=MANAGE, tags=["inbound hooks"], summary="The public URL of an inbound hook")
    async def inbound_url(ctx: HttpContext, env: str, slug: str):
        await platform.state(env)
        if not await InboundHook.filter(env=env, slug=slug).exists():
            raise HTTPException(status_code=404, detail="no such hook")
        return {"url": f"{platform.settings.public_url.rstrip('/')}/hooks/v1/{env}/{slug}"}

    @r.post(f"{base}/webhooks/{{name}}/rotate-secret", auth=MANAGE, tags=["webhooks"], summary="Give an outbound endpoint a new signing secret (shown once)")
    async def rotate_webhook_secret(ctx: HttpContext, env: str, name: str):
        await platform.state(env)
        endpoint = await WebhookEndpoint.get_or_none(env=env, name=name)
        if endpoint is None:
            raise HTTPException(status_code=404, detail="no such webhook")
        secret = f"whsec_{token_source.token_urlsafe(24)}"
        endpoint.secret_ciphertext = platform.box.seal(secret, env)
        await endpoint.save(update_fields=["secret_ciphertext", "updated_at"])
        await changed(ctx, env, "webhook.secret_rotated", name)
        return {"secret": secret}

    @r.get(f"{base}/inbound-calls", auth=MANAGE, tags=["inbound hooks"], summary="Calls to inbound hooks, newest first")
    async def inbound_calls(ctx: HttpContext, env: str):
        await platform.state(env)
        limit, offset = page_params(ctx)
        query = InboundCall.filter(env=env)
        if ctx.query_params.get("hook"):
            query = query.filter(hook=ctx.query_params["hook"])
        if ctx.query_params.get("status"):
            query = query.filter(status=ctx.query_params["status"])
        rows = await query.order_by("-id").offset(offset).limit(limit)
        return {"data": [dump(row, exclude=("body", "headers")) for row in rows]}

    @r.get(f"{base}/inbound-calls/{{call_id}}", auth=MANAGE, tags=["inbound hooks"], summary="One call to an inbound hook")
    async def inbound_call(ctx: HttpContext, env: str, call_id: str):
        await platform.state(env)
        call = await InboundCall.get_or_none(id=call_id.upper(), env=env)
        if call is None:
            raise HTTPException(status_code=404, detail="no such call")
        return dump(call)

    @r.post(f"{base}/inbound-calls/{{call_id}}/replay", auth=MANAGE, tags=["inbound hooks"], summary="Hand a call that was let in to its hook again")
    async def replay_inbound_call(ctx: HttpContext, env: str, call_id: str):
        await platform.state(env)
        call = await InboundCall.get_or_none(id=call_id.upper(), env=env)
        if call is None:
            raise HTTPException(status_code=404, detail="no such call")
        if call.status == "rejected":
            raise HTTPException(status_code=409, detail="This call was refused when it arrived, so it was never verified. Only calls that were let in can be sent again.")
        if call.truncated:
            raise HTTPException(status_code=409, detail="Only the first 256 KB of this call was kept, so it cannot be sent again.")
        hook = await InboundHook.get_or_none(env=env, slug=call.hook)
        if hook is None:
            raise HTTPException(status_code=404, detail="The hook this call came to no longer exists.")
        state = await platform.state(env)
        body = (call.body or "").encode()
        headers = {k: v for k, v in (call.headers or {}).items() if v not in ("(present)", "(missing)")}
        given = inbound.envelope(call.hook, headers, body, hook.signature_header)
        try:
            result = await inbound.start(platform, state, env, hook, given)
        except Exception as exc:
            await inbound.record(env, hook, status="failed", http_status=500, headers=call.headers or {}, body=body, error=str(exc), replay_of=call.id)
            raise
        copy_id = await inbound.record(env, hook, status="accepted", http_status=202, headers=call.headers or {}, body=body, result=result, replay_of=call.id)
        await audit(ctx, "inbound_hook.replayed", env=env, target=call.hook, details={"call": call.id, "copy": copy_id})
        return {"call_id": copy_id, **result}

    @r.post(f"{base}/schedules/{{name}}/run", auth=MANAGE, tags=["schedules"], summary="Fire a schedule now")
    async def run_schedule(ctx: HttpContext, env: str, name: str):
        await platform.state(env)
        schedule = await Schedule.get_or_none(env=env, name=name)
        if schedule is None:
            raise HTTPException(status_code=404, detail="no such schedule")
        spec = {
            "kind": "schedule", "id": schedule.id, "env": env, "cron": schedule.cron, "every": schedule.interval_seconds,
            "target_type": schedule.target_type, "target": schedule.target, "payload": schedule.payload, "name": f"{env}/{schedule.name}",
        }
        await PlatformScheduler(platform).fire(spec, manual=True)
        await schedule.refresh_from_db()
        return {"last_status": schedule.last_status, "run_count": schedule.run_count}

    @r.get(f"{base}/schedules/{{name}}/runs", auth=MANAGE, tags=["schedules"], summary="A schedule's run history, newest first")
    async def schedule_runs(ctx: HttpContext, env: str, name: str):
        await platform.state(env)
        try:
            limit = max(1, min(200, int(ctx.query_params.get("limit") or 50)))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="limit is a number from 1 to 200") from exc
        rows = await ScheduleRun.filter(env=env, schedule=name).order_by("-fired_at").limit(limit)
        job_ids = [row.job_id for row in rows if row.job_id]
        jobs = {job.id: job for job in await JobRun.filter(id__in=job_ids)} if job_ids else {}
        flows = {run.job_id: run for run in await FlowRun.filter(job_id__in=job_ids)} if job_ids else {}
        results = {
            "completed": "succeeded", "succeeded": "succeeded", "failed": "failed", "dead": "failed",
            "active": "running", "retrying": "running", "queued": "waiting", "delayed": "waiting",
        }
        runs = []
        for row in rows:
            job = jobs.get(row.job_id) if row.job_id else None
            flow = flows.get(row.job_id) if row.job_id else None
            result = results.get(job.status, job.status) if job else None
            if flow is not None and flow.status in ("succeeded", "failed"):
                result = flow.status
            runs.append({
                "id": row.id, "fired_at": row.fired_at.isoformat() if row.fired_at else None, "status": row.status, "manual": row.manual,
                "result": result, "duration_ms": (flow.duration_ms if flow else None) or (job.duration_ms if job else None),
                "error": row.error or (flow.error if flow else None) or (job.error if job else None),
                "job_id": row.job_id, "flow_run": flow.id if flow else None,
                "finished_at": job.finished_at.isoformat() if job and job.finished_at else None,
            })
        return {"schedule": name, "runs": runs}
