"""The project's plan limits and how much of each is used, asked of the services that hold the numbers."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from nesto.container import Nesto
from nesto.delivery.mail.models import MailLog
from nesto.observe import feeds, registry
from nesto.observe.health.advisor import count_rows, month
from nesto.observe.requests.ingest import BANDWIDTH_METRIC, REQUESTS_METRIC
from nesto.observe.requests.models import MetricCounter

REPORTED = (
    ("monthly_request_limit", "API requests", "Traffic", "count", "month"),
    ("monthly_bandwidth_bytes", "Bandwidth", "Traffic", "bytes", "month"),
    ("max_active_connections", "Realtime connections", "Traffic", "count", "total"),
    ("max_realtime_messages_per_month", "Realtime messages", "Traffic", "count", "month"),
    ("max_realtime_channels", "Realtime channels", "Traffic", "count", "total"),
    ("max_database_bytes", "PostgreSQL storage", "Data", "bytes", "total"),
    ("max_storage_bytes", "Object storage", "Data", "bytes", "total"),
    ("max_buckets", "Storage buckets", "Data", "count", "total"),
    ("max_upload_bytes", "Largest upload", "Data", "bytes", "item"),
    ("max_backups", "Backups", "Data", "count", "total"),
    ("max_users_per_month", "Monthly active users", "People", "count", "month"),
    ("max_active_users", "Users", "People", "count", "total"),
    ("max_api_keys", "Environment API keys", "People", "count", "total"),
    ("max_user_api_keys_per_user", "API keys per user", "People", "count", "item"),
    ("max_auth_sessions_per_user", "Sessions per user", "People", "count", "item"),
    ("max_mfa_factors_per_user", "Second factors per user", "People", "count", "item"),
    ("max_auth_providers", "Sign-in providers", "People", "count", "item"),
    ("max_flow_runs_per_month", "Flow runs", "Automation", "count", "month"),
    ("max_scheduled_jobs", "Scheduled tasks", "Automation", "count", "total"),
    ("max_emails_per_month", "Emails sent", "Automation", "count", "month"),
    ("max_pawabase_emails_per_month", "Emails sent through Pawabase mail", "Automation", "count", "month"),
    ("max_webhooks", "Outbound webhooks", "Automation", "count", "total"),
    ("max_inbound_hooks", "Inbound webhooks", "Automation", "count", "total"),
    ("max_environments", "Environments", "Project", "count", "total"),
)
PER_ITEM = frozenset(name for name, _, _, _, kind in REPORTED if kind == "item")
MONTHLY = frozenset(name for name, _, _, _, kind in REPORTED if kind == "month")


async def _count(n: Nesto, service: str, path: str, env: str) -> int | None:
    try:
        return await count_rows(n, service, path, env)
    except feeds.SourceDown:
        return None


async def _month_traffic(env: str, start: datetime) -> tuple[int, int]:
    requests = bandwidth = 0
    for row in await MetricCounter.filter(env=env, window__gte=start, name__in=[REQUESTS_METRIC, BANDWIDTH_METRIC]):
        if row.name == REQUESTS_METRIC:
            requests += int(row.count or 0)
        elif row.tags == "dir=out":
            bandwidth += int(row.value or 0)
    return requests, bandwidth


async def usage_report(n: Nesto, env: str) -> list[dict[str, Any]]:
    """Each reported limit with what it allows (``0`` when the project has none) and what is used now."""
    limits = await registry.limits(n, env)
    period, start = month()
    requests, bandwidth = await _month_traffic(env, start)
    emails = await MailLog.filter(env=env, created_at__gte=start).count()
    measures: dict[str, Any] = {
        "monthly_request_limit": requests,
        "monthly_bandwidth_bytes": bandwidth,
        "max_emails_per_month": emails,
        "max_pawabase_emails_per_month": emails,
        "max_api_keys": await _count(n, "kessi", f"/platform/v1/envs/{env}/keys", env),
        "max_buckets": await _count(n, "binx", f"/platform/v1/envs/{env}/buckets", env),
        "max_webhooks": await _count(n, "hustl", f"/platform/v1/envs/{env}/webhooks", env),
        "max_inbound_hooks": await _count(n, "hustl", f"/platform/v1/envs/{env}/inbound-hooks", env),
        "max_scheduled_jobs": await _count(n, "hustl", f"/platform/v1/envs/{env}/schedules", env),
        "max_flow_runs_per_month": None,
        "max_active_users": await _count(n, "kessi", f"/admin/v1/envs/{env}/users", env),
        "max_environments": len(await registry.environments(n)),
        "max_backups": await _count(n, "tendo", f"/platform/v1/envs/{env}/snapshots", env),
        "max_realtime_channels": await _count(n, "pingr", f"/platform/v1/envs/{env}/realtime-channels", env),
    }
    try:
        runs = await feeds.rows(n, env, "flow_runs", since=start)
        measures["max_flow_runs_per_month"] = len(runs)
    except feeds.SourceDown:
        measures["max_flow_runs_per_month"] = None
    try:
        if n.data is not None:
            sized = await n.data.sql(env, "SELECT pg_database_size(current_database())", [], write=False)
        else:
            sized = await feeds.ask(n, "tablo", "/internal/v1/sql", env=env, method="POST", json={"env": env, "sql": "SELECT pg_database_size(current_database())", "params": [], "write": False})
        rows = sized.get("rows") or [[None]]
        measures["max_database_bytes"] = rows[0][0] if isinstance(rows[0], list) else next(iter(rows[0].values()), None)
    except feeds.SourceDown:
        measures["max_database_bytes"] = None
    report = []
    for name, label, group, unit, _kind in REPORTED:
        allowed = registry.allowance(limits, name)
        used = None if name in PER_ITEM else measures.get(name)
        report.append({
            "limit": name, "label": label, "group": group, "unit": unit, "allowed": allowed, "used": used,
            "percent": round(100 * used / allowed, 1) if used is not None and allowed else None,
            "period": period if name in MONTHLY else None,
        })
    return report
