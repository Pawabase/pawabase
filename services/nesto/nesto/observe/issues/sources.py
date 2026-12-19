"""Where failures come from, read a window at a time.

Each source is a table the platform already writes (requests, jobs, flow runs, webhook deliveries, mail). A failure is read by the time
its row last changed (``updated_at``), not when it was made: a job, a delivery or a message is created, retried, and marked failed later,
so its creation time is long past when it fails. Rows come back oldest first, shaped as the failure feed shapes them
(``observability.traces.SHAPE``), each with ``ref`` (which row) and ``changed`` (its ``updated_at``) added.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from nesto.container import Nesto
from nesto.delivery.mail.models import MailLog
from nesto.observe import feeds, registry
from nesto.observe.requests.models import RequestLog
from nesto.observe.traces.service import SHAPE

Reader = Callable[[Nesto, datetime, datetime, int], Awaitable[list[dict[str, Any]]]]


def _aware(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            pass
    return datetime.now(UTC)


def _finish(service: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    shaped = []
    for row in rows:
        failure = SHAPE[service](row)
        failure["ref"] = failure["id"]  # "request:<id>", "job:<id>" …: which row
        failure["changed"] = _aware(row.get("updated_at") or row.get("created_at"))
        shaped.append(failure)
    return shaped


def _as_dict(row: Any) -> dict[str, Any]:
    if isinstance(row, dict):
        return dict(row)
    meta = getattr(row, "_meta", None)
    if meta is not None:
        return {name: getattr(row, name, None) for name in meta.fields_db_projection}
    return dict(row)


async def _requests(n: Nesto, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    rows = (
        await RequestLog.filter(status__gte=500, updated_at__gt=start, updated_at__lte=end)
        .order_by("updated_at", "id")
        .limit(limit)
        .values("id", "request_id", "env", "method", "path", "route", "status", "error", "notes", "started_at", "duration_ms", "updated_at")
    )
    return _finish("api", rows)


async def _from_hustl(n: Nesto, kind: str, service: str, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for env in await registry.environments(n):
        try:
            rows = await feeds.rows(n, env, kind, status="failed", updated_since=start, cap=limit)
        except feeds.SourceDown:
            continue
        for row in rows:
            changed = _aware(row.updated_at or row.created_at)
            if start < changed <= end:
                found.append(_as_dict(row))
    found.sort(key=lambda row: (_aware(row.get("updated_at") or row.get("created_at")), str(row.get("id"))))
    return _finish(service, found[:limit])


async def _flows(n: Nesto, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    return await _from_hustl(n, "flow_runs", "flows", start, end, limit)


async def _jobs(n: Nesto, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    # A job that ran a flow which failed is counted once, as the flow run: it names the step that broke.
    jobs = await _from_hustl(n, "jobs", "jobs", start, end, limit)
    flow_jobs: set[str] = set()
    for env in await registry.environments(n):
        try:
            for run in await feeds.rows(n, env, "flow_runs", status="failed", updated_since=start, cap=limit):
                if run.job_id:
                    flow_jobs.add(str(run.job_id))
        except feeds.SourceDown:
            continue
    return [job for job in jobs if str(job.get("id", "")).removeprefix("job:") not in flow_jobs]


async def _webhooks(n: Nesto, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for env in await registry.environments(n):
        try:
            rows = await feeds.rows(n, env, "webhook_deliveries", status="failed", updated_since=start, cap=limit)
        except feeds.SourceDown:
            continue
        urls = {}
        try:
            urls = {hook.name: hook.url for hook in await feeds.rows(n, env, "webhooks")}
        except feeds.SourceDown:
            pass
        for row in rows:
            data = _as_dict(row)
            data.setdefault("env", env)
            data.setdefault("endpoint", data.get("endpoint") or data.get("webhook"))
            data.setdefault("url", data.get("url") or urls.get(data.get("endpoint")))
            changed = _aware(data.get("updated_at") or data.get("created_at"))
            if start < changed <= end:
                found.append(data)
    found.sort(key=lambda row: (_aware(row.get("updated_at") or row.get("created_at")), str(row.get("id"))))
    return _finish("webhooks", found[:limit])


async def _mail(n: Nesto, start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    rows = (
        await MailLog.filter(status="failed", updated_at__gt=start, updated_at__lte=end)
        .order_by("updated_at", "id")
        .limit(limit)
        .values("id", "env", "to", "subject", "template", "status", "error", "source", "attempts", "created_at", "updated_at")
    )
    return _finish("mail", rows)


@dataclass(frozen=True, slots=True)
class Source:
    name: str
    read: Reader


SOURCES: tuple[Source, ...] = (
    Source("api", _requests),
    Source("flows", _flows),
    Source("jobs", _jobs),
    Source("webhooks", _webhooks),
    Source("mail", _mail),
)
