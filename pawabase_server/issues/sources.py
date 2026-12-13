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

from tortoise.expressions import Subquery

from pawabase_server.db.models import FlowRun, JobRun, MailLog, RequestLog, WebhookDelivery
from pawabase_server.observability.traces import SHAPE

Reader = Callable[[datetime, datetime, int], Awaitable[list[dict[str, Any]]]]


def _aware(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    return datetime.now(UTC)


def _finish(service: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    shaped = []
    for row in rows:
        failure = SHAPE[service](row)
        failure["ref"] = failure["id"]  # "request:<id>", "job:<id>" …: which row
        failure["changed"] = _aware(row["updated_at"])
        shaped.append(failure)
    return shaped


async def _requests(start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    rows = (
        await RequestLog.filter(status__gte=500, updated_at__gt=start, updated_at__lte=end)
        .order_by("updated_at", "id")
        .limit(limit)
        .values("id", "request_id", "env", "method", "path", "route", "status", "error", "notes", "started_at", "duration_ms", "updated_at")
    )
    return _finish("api", rows)


async def _flows(start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    rows = (
        await FlowRun.filter(status="failed", updated_at__gt=start, updated_at__lte=end)
        .order_by("updated_at", "id")
        .limit(limit)
        .values("id", "env", "flow", "trigger", "status", "error", "trace", "duration_ms", "request_id", "job_id", "created_at", "updated_at")
    )
    return _finish("flows", rows)


async def _jobs(start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    # A job that ran a flow which failed is counted once, as the flow run: it names the step that broke.
    flow_jobs = Subquery(FlowRun.filter(status="failed").exclude(job_id=None).values("job_id"))
    rows = (
        await JobRun.filter(status="failed", updated_at__gt=start, updated_at__lte=end)
        .exclude(id__in=flow_jobs)
        .order_by("updated_at", "id")
        .limit(limit)
        .values("id", "env", "job", "target", "source", "status", "error", "attempts", "max_attempts", "worker", "request_id", "duration_ms",
                "created_at", "finished_at", "updated_at")
    )
    return _finish("jobs", rows)


async def _webhooks(start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
    rows = (
        await WebhookDelivery.filter(status="failed", updated_at__gt=start, updated_at__lte=end)
        .order_by("updated_at", "id")
        .limit(limit)
        .values("id", "event_id", "event", "status", "attempts", "response_status", "error", "duration_ms", "created_at", "updated_at",
                "endpoint__name", "endpoint__url", "endpoint__environment__name")
    )
    return _finish("webhooks", rows)


async def _mail(start: datetime, end: datetime, limit: int) -> list[dict[str, Any]]:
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
