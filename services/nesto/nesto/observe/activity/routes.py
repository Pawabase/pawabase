"""The audit log, MCP activity, an environment's overview, analytics and configuration, and the cache, over the management API."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from gatekit import manage, require_service
from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException
from sillo.responses import PlainTextResponse

from nesto.container import nesto_of
from nesto.control.environments import envvars
from nesto.delivery import state as delivery_state
from nesto.delivery.mail.models import MailLog
from nesto.delivery.secrets.models import Secret
from nesto.observe import feeds, registry
from nesto.observe.activity import audit_log as audit_log_store
from nesto.observe.activity.analytics import DEFAULT_RANGE, environment_analytics
from nesto.observe.activity.models import ActivityEvent, AuditEntry
from nesto.observe.common import audit, dump, page_params
from nesto.observe.health.advisor import count_rows

#: Each definition the overview counts, and the list that holds it.
COUNTED = (
    ("resources", "tablo", "resources"), ("routes", "hustl", "routes"), ("flows", "hustl", "flows"), ("policies", "kessi", "policies"),
    ("schemas", "tablo", "schemas"), ("buckets", "binx", "buckets"), ("webhooks", "hustl", "webhooks"), ("subscriptions", "hustl", "subscriptions"),
    ("schedules", "hustl", "schedules"), ("keys", "kessi", "keys"),
)  # fmt: skip
#: Limit variable key, and the setting holding the instance-wide value (``None`` where only the gateway knows it).
LIMITS = (("MAX_USERS", None), ("MAX_API_KEYS_PER_ENVIRONMENT", None), ("MAX_UPLOAD_BYTES", None))


class InvalidateBody(BaseModel):
    tags: list[str] = Field(default_factory=list)
    resources: list[str] = Field(default_factory=list)


def own_audit_filters(ctx: HttpContext) -> dict[str, str]:
    """The audit log's filters as asked, with the key held to environments it reaches.

    A key reads the environment it asks for when it reaches it, and the one it is serving otherwise.
    """
    context = require_service(ctx)
    filters = dict(ctx.query_params)
    reached = context.environments or (context.env,)
    if filters.get("env") not in reached:
        filters["env"] = context.env or reached[0]
    return filters


def _custom_window(start: str | None, end: str | None) -> tuple[datetime, datetime] | None:
    """A custom analytics window from ``from`` and ``to`` ISO timestamps; nothing when either is missing or unreadable."""
    if not start or not end:
        return None
    try:
        first = datetime.fromisoformat(start.replace("Z", "+00:00"))
        last = datetime.fromisoformat(end.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, "from and to must be ISO 8601 timestamps") from None
    if last <= first:
        raise HTTPException(422, "to must be after from")
    return first, last


def _export(body: str, content_type: str, name: str) -> PlainTextResponse:
    return PlainTextResponse(body, headers={"content-disposition": f'attachment; filename="{name}"'}, content_type=content_type)


async def mail_setup(ctx: HttpContext, env: str) -> dict[str, Any]:
    n = nesto_of(ctx)
    try:
        return n.mail.describe(await delivery_state.load(n, env))
    except Exception:  # noqa: BLE001 - the overview answers without it
        return {"configured": False, "suppressed": True}


def register(r: Router) -> None:
    base = "/envs/{env}"

    @r.get("/audit", tags=["observability"], summary="Management-plane audit log")
    async def audit_log(ctx: HttpContext):
        """Filter with ``env``, ``action`` (``webhook.*`` for a service), ``actor``, ``target``, ``since``, ``until``. An API key
        reads its own environment's entries only, whatever ``env`` it asks for."""
        await nesto_of(ctx).observe.events.drain()
        limit, offset = page_params(ctx)
        try:
            query = audit_log_store.query(own_audit_filters(ctx))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"since/until must be ISO times: {exc}") from exc
        return {"data": [dump(row) for row in await query.order_by("-id").offset(offset).limit(limit)]}

    @r.get(f"{base}/audit", tags=["observability"], summary="One environment's audit log")
    async def env_audit_log(ctx: HttpContext, env: str):
        """The audit log held to one environment. Filter with ``action`` (``webhook.*`` for a service), ``actor``, ``target``, ``since``
        and ``until``; ``env`` is always the one in the path."""
        manage(ctx, env)
        await registry.known(nesto_of(ctx), env)
        await nesto_of(ctx).observe.events.drain()
        limit, offset = page_params(ctx)
        try:
            query = audit_log_store.query({**dict(ctx.query_params), "env": env})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"since/until must be ISO times: {exc}") from exc
        return {"data": [dump(row) for row in await query.order_by("-id").offset(offset).limit(limit)]}

    @r.get(f"{base}/audit/export", tags=["observability"], summary="Download one environment's audit log (JSON lines or CSV)")
    async def env_audit_export(ctx: HttpContext, env: str):
        manage(ctx, env)
        await registry.known(nesto_of(ctx), env)
        await nesto_of(ctx).observe.events.drain()
        fmt = ctx.query_params.get("format") or "jsonl"
        if fmt not in ("jsonl", "csv"):
            raise HTTPException(status_code=400, detail="format is jsonl or csv")
        try:
            body, content_type = await audit_log_store.export({**dict(ctx.query_params), "env": env}, fmt)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"since/until must be ISO times: {exc}") from exc
        return _export(body, content_type, f"pawabase-audit-{env}-{datetime.now(UTC):%Y%m%d}.{fmt}")

    @r.get("/audit/export", tags=["observability"], summary="Download the audit log (JSON lines or CSV)")
    async def audit_export(ctx: HttpContext):
        await nesto_of(ctx).observe.events.drain()
        fmt = ctx.query_params.get("format") or "jsonl"
        if fmt not in ("jsonl", "csv"):
            raise HTTPException(status_code=400, detail="format is jsonl or csv")
        try:
            body, content_type = await audit_log_store.export(own_audit_filters(ctx), fmt)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"since/until must be ISO times: {exc}") from exc
        return _export(body, content_type, f"pawabase-audit-{datetime.now(UTC):%Y%m%d}.{fmt}")

    @r.get(f"{base}/mcp/activity", tags=["observability"], summary="What AI clients did over MCP in this environment")
    async def mcp_activity(ctx: HttpContext, env: str):
        """Tool calls made over MCP, newest first: the tool, the key that made it, and whether it worked. Argument values are never kept."""
        manage(ctx, env)
        await registry.known(nesto_of(ctx), env)
        await nesto_of(ctx).observe.events.drain()
        limit, offset = page_params(ctx)
        rows = AuditEntry.filter(env=env, action="mcp.tool")
        if ctx.query_params.get("actor"):
            rows = rows.filter(actor=ctx.query_params["actor"])
        return {"data": [dump(row) for row in await rows.order_by("-id").offset(offset).limit(limit)]}

    @r.get(f"{base}/configuration", tags=["environments"], summary="The infrastructure and limits an environment runs under, and which variable each comes from")
    async def configuration(ctx: HttpContext, env: str):
        manage(ctx, env)
        await registry.known(nesto_of(ctx), env)
        prefix = envvars.prefix_for(env)
        mail = await mail_setup(ctx, env)
        limits = []
        for key, _ in LIMITS:
            own = envvars.get(env, key)
            limits.append({
                "key": key, "value": own, "source": "environment" if own is not None else "default", "variable": f"{prefix}_{key}",
                "global_variable": f"PAWABASE_{key}",
            })  # fmt: skip
        return {
            "database": {"source": "environment" if envvars.get(env, "DATA_URL") else "default", "variable": f"{prefix}_DATA_URL"},
            "storage": {"driver": envvars.get(env, "STORAGE_DRIVER") or "local", "source": "environment" if envvars.get(env, "STORAGE_DRIVER") else "default", "variable": f"{prefix}_STORAGE_*"},
            "mail": {"configured": bool(mail.get("configured")), "suppressed": bool(mail.get("suppressed")), "variable": f"{prefix}_MAIL_*"},
            "limits": limits,
            "pool": {"min": None, "max": None},
            "variables": {"environment_prefix": f"{prefix}_", "global_prefix": "PAWABASE_"},
        }

    @r.get(f"{base}/overview", tags=["observability"], summary="Everything about an environment at a glance")
    async def overview(ctx: HttpContext, env: str):
        manage(ctx, env)
        n = nesto_of(ctx)
        row = await registry.known(n, env)
        await n.observe.fresh()
        day = datetime.now(UTC) - timedelta(days=1)
        down: set[str] = set()
        counts: dict[str, int | None] = {}
        for name, service, path in COUNTED:
            try:
                counts[name] = await count_rows(n, service, f"/platform/v1/envs/{env}/{path}", env)
            except feeds.SourceDown as exc:
                down.add(exc.service)
                counts[name] = None
        counts["secrets"] = await Secret.filter(env=env).count()
        runs = await feeds.or_empty(feeds.rows(n, env, "flow_runs", since=day), down)
        jobs = await feeds.or_empty(feeds.rows(n, env, "jobs", since=day), down)
        telemetry = ctx.base_app.state.get("pawabase.telemetry")
        mail = await mail_setup(ctx, env)
        return {
            "env": env,
            "version": row.get("version"),
            "counts": {**{name: counts[name] for name, _, _ in COUNTED[:-1]}, "secrets": counts["secrets"], "keys": counts["keys"]},
            "last_24h": {
                "events": await ActivityEvent.filter(env=env, occurred_at__gte=day).count(),
                "flow_runs": len(runs),
                "flow_failures": sum(1 for run in runs if run.status == "failed"),
                "jobs": len(jobs),
                "job_failures": sum(1 for job in jobs if job.status == "failed"),
                "mail": await MailLog.filter(env=env, created_at__gte=day).count(),
            },
            "requests": telemetry.summary() if telemetry else None,
            "analytics": await environment_analytics(n, env, ctx.query_params.get("range", DEFAULT_RANGE)),
            "problems": [],
            "infrastructure": {
                "database": "configured" if envvars.get(env, "DATA_URL") else "platform default",
                "storage": envvars.get(env, "STORAGE_DRIVER") or "local",
                "mail": "configured" if mail.get("configured") else "suppressed (not configured)",
                "cache": "redis" if n.redis is not None else "none",
                "queue": "hustl",
                "events": "redis" if n.redis is not None else "memory",
            },
            "unavailable": sorted(down),
        }

    @r.get(f"{base}/analytics", tags=["observability"], summary="Requests, errors, latency, events and flow runs over time")
    async def analytics(ctx: HttpContext, env: str):
        manage(ctx, env)
        n = nesto_of(ctx)
        await registry.known(n, env)
        await n.observe.fresh()
        window = _custom_window(ctx.query_params.get("from"), ctx.query_params.get("to"))
        return await environment_analytics(n, env, ctx.query_params.get("range", DEFAULT_RANGE), window)

    @r.get("/overview", tags=["observability"], summary="Runtime overview")
    async def installation(ctx: HttpContext):
        require_service(ctx)
        n = nesto_of(ctx)
        return {
            "name": n.settings.project_ref,
            "environments": len(await registry.environments(n)),
            "started_at": n.observe.started_at.isoformat(),
            "events_backend": "redis" if n.redis is not None else "memory",
            "queue_backend": "hustl",
            "cache_backend": "redis" if n.redis is not None else "none",
            "data_sources": {},
        }

    @r.get("/cache", tags=["cache"], summary="Cache statistics")
    async def cache_stats(ctx: HttpContext):
        context = require_service(ctx)
        answer = await feeds.ask(nesto_of(ctx), "tablo", "/internal/v1/cache/stats", env=context.env, missing={})
        return {"backend": answer.get("backend") or "none", "stats": answer.get("stats") or {}}

    @r.post(f"{base}/cache/invalidate", tags=["cache"], request_model=InvalidateBody, summary="Invalidate cached entries by tag")
    async def invalidate(ctx: HttpContext, env: str, payload: InvalidateBody):
        manage(ctx, env)
        tags = list(payload.tags) + [f"resource:{name}" for name in payload.resources]
        answer = await feeds.ask(nesto_of(ctx), "tablo", "/internal/v1/cache/invalidate", env=env, method="POST", json={"env": env, "tags": tags}, missing={})
        await audit(ctx, "cache.invalidated", env=env, details={"tags": tags})
        return {"invalidated": answer.get("invalidated", 0)}
