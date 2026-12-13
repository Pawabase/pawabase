"""Following a failure across the platform: one feed of everything that broke, and the whole story behind any one of them.

Nothing new is recorded for this. Each part of the platform already keeps its own history: requests (with their spans and logs), queued
jobs, flow runs (with every step), events, webhook deliveries and mail. They share ids: a job, a flow run and an event carry the request id
that caused them, a flow run carries the job that ran it, and a delivery carries its event. This module reads those rows and joins them.

:func:`failures` is the feed: newest first, one shape for every kind of failure (the service, the project and environment, the exact step,
the error's kind and message, and a reference to its trace). :func:`trace` takes any reference (a request id, or ``job:``, ``flow:``,
``event:``, ``webhook:`` or ``mail:`` and an id) and returns everything connected to it as a timeline: the request with its spans, the
events it emitted, the jobs it queued, the flows they ran with each step, and the deliveries those events caused.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

from tortoise.expressions import Subquery
from tortoise.functions import Count

from pawabase_server.db.models import (
    Environment,
    EventLog,
    FlowRun,
    JobRun,
    MailLog,
    RequestLog,
    WebhookDelivery,
)

#: The services a failure can come from, in the order Sonar lists them.
SERVICES = ("api", "jobs", "flows", "webhooks", "mail")
#: Most failures one call returns.
MAX_LIMIT = 500
#: The longest window the feed looks back over (the request log keeps about this long).
MAX_MINUTES = 7 * 24 * 60
#: Most rows of any one kind gathered into a trace: a request that queued thousands of jobs still answers quickly.
MAX_PER_KIND = 200
#: ``package.module.Kind: message``: how errors are stored as text.
_ERROR = re.compile(
    r"^\s*(?:[A-Za-z_][\w]*\.)*([A-Z][\w]*(?:Error|Exception|Refused|Failed|Timeout|Denied|Invalid|Exceeded)?)\s*:\s*(.*)$",
    re.S,
)


class TraceNotFound(LookupError):
    """No row matches the reference."""


# ── shaping ──────────────────────────────────────────────────────────────


def split_error(text: str | None) -> tuple[str | None, str | None]:
    """``("FlowError", "secret 'X' is not set")`` from ``"pawabase_server.flows.engine.FlowError: secret 'X' is not set"``."""
    if not text:
        return None, None
    first = str(text).strip()
    match = _ERROR.match(first.split("\n", 1)[0]) if first else None
    if match and match.group(1)[:1].isupper():
        rest = first.split("\n", 1)
        message = match.group(2).strip() + (("\n" + rest[1]) if len(rest) > 1 else "")
        return match.group(1), message.strip()
    return None, first


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).astimezone(UTC).isoformat()
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), UTC).isoformat()
    return str(value)


def _when(value: Any) -> datetime | None:
    """Any stored time (a datetime, an ISO string, epoch seconds) as an aware datetime."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), UTC)
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _ms_between(start: datetime | None, end: datetime | None) -> float | None:
    if start is None or end is None:
        return None
    return round((end - start).total_seconds() * 1000, 3)


def failing_step(steps: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """The flow step that failed: the last one with an error (a flow can catch an error and fail later)."""
    found = None
    for step in steps or []:
        if step.get("status") in ("failed", "error") or step.get("error"):
            found = step
    return found


def failing_span(spans: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """The innermost span that failed in a request: where the error started, not every span it passed back through."""
    failed = [s for s in spans or [] if s.get("status") == "error"]
    if not failed:
        return None
    parents = {s.get("parent") for s in failed}
    leaves = [s for s in failed if s.get("id") not in parents]
    return (leaves or failed)[-1]


async def project_of_envs(names: set[str]) -> dict[str, str | None]:
    """Each environment's project slug (None for an environment with no project)."""
    if not names:
        return {}
    rows = await Environment.filter(name__in=list(names)).values("name", "project__slug")
    found = {row["name"]: row.get("project__slug") for row in rows}
    return {name: found.get(name) for name in names}


async def envs_of_project(slug: str) -> list[str]:
    return list(await Environment.filter(project__slug=slug).values_list("name", flat=True))


# ── the feed ─────────────────────────────────────────────────────────────


def _request_failure(row: dict[str, Any]) -> dict[str, Any]:
    notes = row.get("notes") or {}
    span = failing_span(notes.get("spans"))
    kind, message = split_error(
        row.get("error") or notes.get("error") or (span or {}).get("attrs", {}).get("error")
    )
    return {
        "id": f"request:{row['id']}",
        "at": _iso(row["started_at"]),
        "service": "api",
        "env": row["env"],
        "title": f"{row['method']} {row.get('route') or row['path']}",
        "status": row["status"],
        "kind": kind or f"HTTP {row['status']}",
        "message": message or "The request failed without a message.",
        "step": f"{span['kind']}: {span['name']}" if span else None,
        "duration_ms": row.get("duration_ms"),
        "trace": row["request_id"],
    }


def _job_failure(row: dict[str, Any]) -> dict[str, Any]:
    kind, message = split_error(row.get("error"))
    return {
        "id": f"job:{row['id']}",
        "at": _iso(row.get("finished_at") or row["created_at"]),
        "service": "jobs",
        "env": row["env"],
        "title": f"{row['job']} → {row['target']}" if row.get("target") else row["job"],
        "status": row["status"],
        "kind": kind or "JobFailed",
        "message": message or "The job failed without a message.",
        "step": f"attempt {row.get('attempts') or 1} of {row.get('max_attempts') or 1}"
        + (f" on {row['worker']}" if row.get("worker") else ""),
        "duration_ms": row.get("duration_ms"),
        "trace": row.get("request_id") or f"job:{row['id']}",
        "source": row.get("source"),
    }


def _flow_failure(row: dict[str, Any]) -> dict[str, Any]:
    step = failing_step(row.get("trace"))
    kind, message = split_error((step or {}).get("error") or row.get("error"))
    return {
        "id": f"flow:{row['id']}",
        "at": _iso(row["created_at"]),
        "service": "flows",
        "env": row["env"],
        "title": f"flow {row['flow']}",
        "status": row["status"],
        "kind": kind or "FlowFailed",
        "message": message or "The flow failed without a message.",
        "step": f"{step['node']} ({step.get('block')})" if step else None,
        "duration_ms": row.get("duration_ms"),
        "trace": row.get("request_id") or f"flow:{row['id']}",
        "source": row.get("trigger"),
    }


def _webhook_failure(row: dict[str, Any]) -> dict[str, Any]:
    kind, message = split_error(row.get("error"))
    status = row.get("response_status")
    return {
        "id": f"webhook:{row['id']}",
        "at": _iso(row["created_at"]),
        "service": "webhooks",
        "env": row.get("endpoint__environment__name"),
        "title": f"{row['event']} → {row.get('endpoint__name') or 'webhook'}",
        "status": row["status"],
        "kind": kind or (f"HTTP {status}" if status else "DeliveryFailed"),
        "message": message
        or (f"The endpoint answered {status}." if status else "The delivery failed."),
        "step": f"attempt {row.get('attempts') or 1} to {row.get('endpoint__url')}",
        "duration_ms": row.get("duration_ms"),
        "trace": f"event:{row['event_id']}",
    }


def _mail_failure(row: dict[str, Any]) -> dict[str, Any]:
    kind, message = split_error(row.get("error"))
    to = row.get("to") or []
    return {
        "id": f"mail:{row['id']}",
        "at": _iso(row["created_at"]),
        "service": "mail",
        "env": row["env"],
        "title": f"mail to {', '.join(map(str, to[:2]))}{' …' if len(to) > 2 else ''}: {row.get('subject') or row.get('template') or ''}".strip(),
        "status": row["status"],
        "kind": kind or "MailFailed",
        "message": message or "The message could not be sent.",
        "step": f"attempt {row.get('attempts') or 1}"
        + (f" ({row['source']})" if row.get("source") else ""),
        "duration_ms": None,
        "trace": f"mail:{row['id']}",
    }


#: Each service's row (as ``.values()`` gives it) turned into the feed's shape. ``issues.sources`` reads new rows with these too.
SHAPE = {
    "api": _request_failure,
    "jobs": _job_failure,
    "flows": _flow_failure,
    "webhooks": _webhook_failure,
    "mail": _mail_failure,
}


async def failures(
    *,
    minutes: int = 60,
    after: str | None = None,
    env: str | None = None,
    project: str | None = None,
    services: list[str] | None = None,
    query: str | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Everything that failed in the window, newest first, from every part of the platform.

    ``after`` (an ``at`` from an earlier answer) returns only what failed since: what a live view polls with. ``env`` is one environment,
    ``project`` every environment of one project; ``services`` picks among :data:`SERVICES`; ``query`` keeps failures whose message or title
    contains it. Failures of a queued flow job are shown once, as the flow run (it says which step broke).
    """
    minutes = max(1, min(int(minutes or 60), MAX_MINUTES))
    limit = max(1, min(int(limit or 100), MAX_LIMIT))
    wanted = [s for s in (services or SERVICES) if s in SERVICES]
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    newer = _when(after)
    if newer is not None and newer > since:
        since = newer
    envs: list[str] | None = None
    if project:
        envs = await envs_of_project(project)
        if not envs:
            return {"data": [], "window_minutes": minutes, "counts": {s: 0 for s in SERVICES}}
    if env:
        envs = [env] if envs is None else [e for e in envs if e == env]

    def scoped(query_set: Any, field: str = "env") -> Any:
        return query_set.filter(**{f"{field}__in": envs}) if envs is not None else query_set

    found: list[dict[str, Any]] = []
    if "api" in wanted:
        requests = scoped(RequestLog.filter(status__gte=500, started_at__gt=since.isoformat()))
        if query:
            requests = requests.filter(error__icontains=query)
        rows = (
            await requests.order_by("-started_at")
            .limit(limit)
            .values(
                "id",
                "request_id",
                "env",
                "method",
                "path",
                "route",
                "status",
                "error",
                "notes",
                "started_at",
                "duration_ms",
            )
        )
        found += [_request_failure(r) for r in rows]
    if "flows" in wanted:
        flows = scoped(FlowRun.filter(status="failed", created_at__gt=since))
        if query:
            flows = flows.filter(error__icontains=query)
        rows = (
            await flows.order_by("-created_at")
            .limit(limit)
            .values(
                "id",
                "env",
                "flow",
                "trigger",
                "status",
                "error",
                "trace",
                "duration_ms",
                "request_id",
                "job_id",
                "created_at",
            )
        )
        found += [_flow_failure(r) for r in rows]
    if "jobs" in wanted:
        # a job whose flow run failed is shown as that flow run (it names the step); only the others are listed here
        ran_flows = Subquery(
            scoped(FlowRun.filter(status="failed", created_at__gt=since))
            .exclude(job_id=None)
            .values("job_id")
        )
        jobs = scoped(JobRun.filter(status="failed", created_at__gt=since)).exclude(
            id__in=ran_flows
        )
        if query:
            jobs = jobs.filter(error__icontains=query)
        rows = (
            await jobs.order_by("-created_at")
            .limit(limit)
            .values(
                "id",
                "env",
                "job",
                "target",
                "source",
                "status",
                "error",
                "attempts",
                "max_attempts",
                "worker",
                "request_id",
                "duration_ms",
                "created_at",
                "finished_at",
            )
        )
        found += [_job_failure(r) for r in rows]
    if "webhooks" in wanted:
        hooks = WebhookDelivery.filter(status="failed", created_at__gt=since)
        if envs is not None:
            hooks = hooks.filter(endpoint__environment__name__in=envs)
        if query:
            hooks = hooks.filter(error__icontains=query)
        rows = (
            await hooks.order_by("-created_at")
            .limit(limit)
            .values(
                "id",
                "event_id",
                "event",
                "status",
                "attempts",
                "response_status",
                "error",
                "duration_ms",
                "created_at",
                "endpoint__name",
                "endpoint__url",
                "endpoint__environment__name",
            )
        )
        found += [_webhook_failure(r) for r in rows]
    if "mail" in wanted:
        mails = scoped(MailLog.filter(status="failed", created_at__gt=since))
        if query:
            mails = mails.filter(error__icontains=query)
        rows = (
            await mails.order_by("-created_at")
            .limit(limit)
            .values(
                "id",
                "env",
                "to",
                "subject",
                "template",
                "status",
                "error",
                "source",
                "attempts",
                "created_at",
            )
        )
        found += [_mail_failure(r) for r in rows]

    if query:
        needle = query.lower()
        found = [
            f
            for f in found
            if needle in (f["message"] or "").lower()
            or needle in (f["title"] or "").lower()
            or needle in (f["kind"] or "").lower()
        ]
    found.sort(key=lambda f: f["at"] or "", reverse=True)
    found = found[:limit]
    projects = await project_of_envs({f["env"] for f in found if f.get("env")})
    for item in found:
        item["project"] = projects.get(item.get("env")) if item.get("env") else None
    return {
        "data": found,
        "window_minutes": minutes,
        "counts": await counts(since=since, envs=envs),
    }


async def counts(*, since: datetime, envs: list[str] | None = None) -> dict[str, int]:
    """How many failures of each service since a time: the numbers a dashboard shows above the feed."""

    def scoped(query_set: Any) -> Any:
        return query_set.filter(env__in=envs) if envs is not None else query_set

    hooks = WebhookDelivery.filter(status="failed", created_at__gt=since)
    if envs is not None:
        hooks = hooks.filter(endpoint__environment__name__in=envs)
    flow_jobs = Subquery(
        scoped(FlowRun.filter(status="failed", created_at__gt=since))
        .exclude(job_id=None)
        .values("job_id")
    )
    return {
        "api": await scoped(
            RequestLog.filter(status__gte=500, started_at__gt=since.isoformat())
        ).count(),
        "jobs": await scoped(JobRun.filter(status="failed", created_at__gt=since))
        .exclude(id__in=flow_jobs)
        .count(),
        "flows": await scoped(FlowRun.filter(status="failed", created_at__gt=since)).count(),
        "webhooks": await hooks.count(),
        "mail": await scoped(MailLog.filter(status="failed", created_at__gt=since)).count(),
    }


async def top(
    *, minutes: int = 60, env: str | None = None, project: str | None = None, limit: int = 10
) -> list[dict[str, Any]]:
    """The failures that repeat most in the window, grouped by service, environment and what failed: where to look first."""
    since = datetime.now(UTC) - timedelta(minutes=max(1, min(int(minutes or 60), MAX_MINUTES)))
    envs = await envs_of_project(project) if project else None
    if env:
        envs = [env] if envs is None else [e for e in envs if e == env]

    def scoped(query_set: Any) -> Any:
        return query_set.filter(env__in=envs) if envs is not None else query_set

    groups: list[dict[str, Any]] = []
    for row in (
        await scoped(RequestLog.filter(status__gte=500, started_at__gt=since.isoformat()))
        .annotate(n=Count("id"))
        .group_by("env", "route", "status")
        .values("env", "route", "status", "n")
    ):
        groups.append(
            {
                "service": "api",
                "env": row["env"],
                "what": f"{row['route']} → {row['status']}",
                "count": int(row["n"]),
            }
        )
    for row in (
        await scoped(FlowRun.filter(status="failed", created_at__gt=since))
        .annotate(n=Count("id"))
        .group_by("env", "flow")
        .values("env", "flow", "n")
    ):
        groups.append(
            {
                "service": "flows",
                "env": row["env"],
                "what": f"flow {row['flow']}",
                "count": int(row["n"]),
            }
        )
    flow_jobs = Subquery(
        scoped(FlowRun.filter(status="failed", created_at__gt=since))
        .exclude(job_id=None)
        .values("job_id")
    )
    jobs = scoped(JobRun.filter(status="failed", created_at__gt=since)).exclude(id__in=flow_jobs)
    for row in (
        await jobs.annotate(n=Count("id"))
        .group_by("env", "job", "target")
        .values("env", "job", "target", "n")
    ):
        groups.append(
            {
                "service": "jobs",
                "env": row["env"],
                "what": f"{row['job']} → {row['target']}",
                "count": int(row["n"]),
            }
        )
    groups.sort(key=lambda g: g["count"], reverse=True)
    groups = groups[:limit]
    projects = await project_of_envs({g["env"] for g in groups})
    for group in groups:
        group["project"] = projects.get(group["env"])
    return groups


# ── one trace ────────────────────────────────────────────────────────────


def _error_of(
    text: str | None, *, step: str | None = None, traceback: str | None = None
) -> dict[str, Any] | None:
    if not text and not traceback:
        return None
    kind, message = split_error(text)
    return {"kind": kind, "message": message, "step": step, "traceback": traceback}


def _node(
    *,
    id: str,
    service: str,
    name: str,
    status: str,
    start: datetime | None,
    duration_ms: float | None,
    error: dict[str, Any] | None = None,
    detail: dict[str, Any] | None = None,
    children: list[dict[str, Any]] | None = None,
    env: str | None = None,
) -> dict[str, Any]:
    return {
        "id": id,
        "service": service,
        "name": name,
        "status": status,
        "env": env,
        "start": _iso(start),
        "duration_ms": duration_ms,
        "error": error,
        "detail": detail or {},
        "children": children or [],
    }


def _request_node(row: RequestLog) -> dict[str, Any]:
    notes = row.notes or {}
    start = _when(row.started_at)
    spans = notes.get("spans") or []
    span = failing_span(spans)
    error = _error_of(
        row.error or notes.get("error") or (span or {}).get("attrs", {}).get("error"),
        step=f"{span['kind']}: {span['name']}" if span else None,
        traceback=notes.get("traceback"),
    )
    children = [
        _node(
            id=f"span:{row.id}:{s.get('id')}",
            service=row.service,
            name=f"{s.get('kind')}: {s.get('name')}",
            status=s.get("status") or "ok",
            start=start + timedelta(milliseconds=float(s.get("start_ms") or 0)) if start else None,
            duration_ms=s.get("duration_ms"),
            error=_error_of((s.get("attrs") or {}).get("error")),
            detail={
                "parent": s.get("parent"),
                **{k: v for k, v in (s.get("attrs") or {}).items() if k != "error"},
            },
        )
        for s in spans
    ]
    return _node(
        id=f"request:{row.id}",
        service="api",
        env=row.env,
        name=f"{row.method} {row.route or row.path}",
        status="failed" if row.status >= 500 else ("refused" if row.status >= 400 else "ok"),
        start=start,
        duration_ms=row.duration_ms,
        error=error,
        detail={
            "status": row.status,
            "path": row.path,
            "service": row.service,
            "role": row.role,
            "user": row.user,
            "ip": row.ip,
            "country": row.country,
            "logs": (notes.get("logs") or [])[-50:],
        },
        children=children,
    )


def _flow_node(row: FlowRun) -> dict[str, Any]:
    step = failing_step(row.trace)
    children = [
        _node(
            id=f"step:{row.id}:{s.get('sequence')}",
            service="flows",
            name=f"{s.get('node')} ({s.get('block')})",
            status="failed"
            if s.get("error") or s.get("status") in ("failed", "error")
            else (s.get("status") or "ok"),
            start=_when(s.get("started_at")),
            duration_ms=s.get("duration_ms"),
            error=_error_of(s.get("error")),
            detail={"input": s.get("input"), "output": s.get("output"), "handle": s.get("handle")},
        )
        for s in (row.trace or [])
    ]
    return _node(
        id=f"flow:{row.id}",
        service="flows",
        env=row.env,
        name=f"flow {row.flow}",
        status=row.status,
        start=_when(row.created_at),
        duration_ms=row.duration_ms,
        error=_error_of(
            (step or {}).get("error") or row.error,
            step=f"{step['node']} ({step.get('block')})" if step else None,
        ),
        detail={
            "trigger": row.trigger,
            "input": row.input,
            "output": row.output,
            "logs": (row.logs or [])[-50:],
            "job_id": row.job_id,
        },
        children=children,
    )


def _job_node(row: JobRun) -> dict[str, Any]:
    started = _when(row.started_at) or _when(row.created_at)
    return _node(
        id=f"job:{row.id}",
        service="jobs",
        env=row.env,
        name=f"{row.job} → {row.target}" if row.target else row.job,
        status=row.status,
        start=_when(row.created_at),
        duration_ms=row.duration_ms
        if row.duration_ms is not None
        else _ms_between(started, _when(row.finished_at)),
        error=_error_of(row.error, step=f"attempt {row.attempts} of {row.max_attempts}"),
        detail={
            "queue": row.queue,
            "source": row.source,
            "attempts": row.attempts,
            "max_attempts": row.max_attempts,
            "worker": row.worker,
            "waited_ms": _waited(row),
            "payload": row.payload,
            "result": row.result,
        },
    )


def _waited(row: JobRun) -> float | None:
    """How long a job sat in the queue before a worker took it (never below zero: the worker's clock and the database's can differ a little)."""
    waited = _ms_between(_when(row.created_at), _when(row.started_at))
    return None if waited is None else max(0.0, waited)


def _event_node(row: EventLog) -> dict[str, Any]:
    return _node(
        id=f"event:{row.event_id}",
        service="events",
        env=row.env,
        name=f"event {row.name}",
        status="ok",
        start=_when(row.occurred_at),
        duration_ms=None,
        detail={
            "source": row.source,
            "actor": row.actor,
            "consumers": row.consumers,
            "payload": row.payload,
        },
    )


def _delivery_node(row: WebhookDelivery, endpoint: dict[str, Any]) -> dict[str, Any]:
    return _node(
        id=f"webhook:{row.id}",
        service="webhooks",
        env=endpoint.get("environment__name"),
        name=f"{row.event} → {endpoint.get('name') or 'webhook'}",
        status=row.status,
        start=_when(row.created_at),
        duration_ms=row.duration_ms,
        error=_error_of(row.error)
        or (
            _error_of(f"HTTP {row.response_status}: the endpoint answered {row.response_status}")
            if row.status == "failed" and row.response_status
            else None
        ),
        detail={
            "url": endpoint.get("url"),
            "attempts": row.attempts,
            "response_status": row.response_status,
            "response_body": (row.response_body or "")[:2000],
            "next_attempt_at": _iso(row.next_attempt_at),
            "delivered_at": _iso(row.delivered_at),
        },
    )


def _mail_node(row: MailLog) -> dict[str, Any]:
    return _node(
        id=f"mail:{row.id}",
        service="mail",
        env=row.env,
        name=f"mail: {row.subject or row.template or ''}".strip(),
        status=row.status,
        start=_when(row.created_at),
        duration_ms=None,
        error=_error_of(row.error),
        detail={
            "to": row.to,
            "template": row.template,
            "source": row.source,
            "attempts": row.attempts,
            "provider_response": row.provider_response,
        },
    )


async def _root_request_id(ref: str) -> tuple[str | None, dict[str, Any]]:
    """The request a reference started from (None when it was not started by a request), and the rows the reference itself names."""
    kind, _, value = ref.partition(":") if ":" in ref else ("", "", ref)
    seed: dict[str, Any] = {}
    if kind == "job" or (not kind and await JobRun.filter(id=value).exists()):
        job = await JobRun.get_or_none(id=value)
        if job is None:
            raise TraceNotFound(ref)
        seed["jobs"] = [job]
        return job.request_id, seed
    if kind == "flow" or (not kind and await FlowRun.filter(id=value).exists()):
        flow = await FlowRun.get_or_none(id=value)
        if flow is None:
            raise TraceNotFound(ref)
        seed["flows"] = [flow]
        if flow.request_id:
            return flow.request_id, seed
        if flow.job_id:
            job = await JobRun.get_or_none(id=flow.job_id)
            if job is not None:
                seed["jobs"] = [job]
                return job.request_id, seed
        return None, seed
    if kind == "event":
        event = await EventLog.get_or_none(event_id=value)
        if event is None:
            raise TraceNotFound(ref)
        seed["events"] = [event]
        return event.request_id, seed
    if kind == "webhook":
        delivery = await WebhookDelivery.get_or_none(id=value)
        if delivery is None:
            raise TraceNotFound(ref)
        event = await EventLog.get_or_none(event_id=delivery.event_id)
        seed["deliveries"] = [delivery]
        if event is not None:
            seed["events"] = [event]
            return event.request_id, seed
        return None, seed
    if kind == "mail":
        mail = await MailLog.get_or_none(id=value)
        if mail is None:
            raise TraceNotFound(ref)
        seed["mail"] = [mail]
        return None, seed
    if kind == "request":
        row = await RequestLog.get_or_none(id=value)
        if row is None:
            raise TraceNotFound(ref)
        return row.request_id, seed
    if (
        await RequestLog.filter(request_id=value).exists()
        or await JobRun.filter(request_id=value).exists()
        or await EventLog.filter(request_id=value).exists()
    ):
        return value, seed
    raise TraceNotFound(ref)


async def trace(ref: str) -> dict[str, Any]:
    """Everything connected to ``ref``, as a timeline. Raises :class:`TraceNotFound` when nothing matches.

    The answer is ``{"id", "request_id", "started_at", "duration_ms", "status", "failed", "envs", "projects", "nodes"}``: ``nodes`` are the
    request(s), events, jobs, flow runs, deliveries and mail involved, each with its start, duration, status, error (kind, message, the step,
    a traceback when one was kept), detail and children (a request's spans, a flow's steps), ordered by when they started.
    """
    ref = (ref or "").strip()
    if not ref:
        raise TraceNotFound(ref)
    request_id, seed = await _root_request_id(ref)
    requests: list[RequestLog] = []
    events: list[EventLog] = list(seed.get("events", []))
    jobs: list[JobRun] = list(seed.get("jobs", []))
    flows: list[FlowRun] = list(seed.get("flows", []))
    deliveries: list[WebhookDelivery] = list(seed.get("deliveries", []))
    mails: list[MailLog] = list(seed.get("mail", []))
    if request_id:
        requests = (
            await RequestLog.filter(request_id=request_id)
            .order_by("started_at")
            .limit(MAX_PER_KIND)
        )
        events = _unique(
            events + await EventLog.filter(request_id=request_id).limit(MAX_PER_KIND), "event_id"
        )
        jobs = _unique(jobs + await JobRun.filter(request_id=request_id).limit(MAX_PER_KIND), "id")
        flows = _unique(
            flows + await FlowRun.filter(request_id=request_id).limit(MAX_PER_KIND), "id"
        )
    job_ids = [j.id for j in jobs]
    if job_ids:
        flows = _unique(flows + await FlowRun.filter(job_id__in=job_ids).limit(MAX_PER_KIND), "id")
    for flow in flows:
        if flow.job_id and flow.job_id not in job_ids:
            job = await JobRun.get_or_none(id=flow.job_id)
            if job is not None:
                jobs.append(job)
                job_ids.append(job.id)
    if events:
        deliveries = _unique(
            deliveries
            + await WebhookDelivery.filter(event_id__in=[e.event_id for e in events]).limit(
                MAX_PER_KIND
            ),
            "id",
        )
    endpoints: dict[str, dict[str, Any]] = {}
    if deliveries:
        for row in await WebhookDelivery.filter(id__in=[d.id for d in deliveries]).values(
            "id", "endpoint__name", "endpoint__url", "endpoint__environment__name"
        ):
            endpoints[row["id"]] = {
                "name": row["endpoint__name"],
                "url": row["endpoint__url"],
                "environment__name": row["endpoint__environment__name"],
            }

    nodes = (
        [_request_node(r) for r in requests]
        + [_event_node(e) for e in events]
        + [_job_node(j) for j in jobs]
        + [_flow_node(f) for f in flows]
        + [_delivery_node(d, endpoints.get(d.id, {})) for d in deliveries]
        + [_mail_node(m) for m in mails]
    )
    if not nodes:
        raise TraceNotFound(ref)
    nodes.sort(key=lambda n: n["start"] or "")
    starts = [_when(n["start"]) for n in nodes if n["start"]]
    ends = [
        _when(n["start"]) + timedelta(milliseconds=float(n["duration_ms"] or 0))  # type: ignore[operator]
        for n in nodes
        if n["start"]
    ]
    began = min(starts) if starts else None
    for item in nodes:
        _offsets(item, began)
    envs = sorted({n["env"] for n in nodes if n.get("env")})
    projects = await project_of_envs(set(envs))
    failed = [n for n in nodes if n["status"] in ("failed", "error") or n["error"]]
    return {
        "id": ref,
        "request_id": request_id,
        "started_at": _iso(began),
        "duration_ms": _ms_between(began, max(ends)) if began and ends else None,
        "status": "failed" if failed else "ok",
        "failed": [
            {"id": n["id"], "service": n["service"], "name": n["name"], "error": n["error"]}
            for n in failed
        ],
        "envs": envs,
        "projects": sorted({p for p in projects.values() if p}),
        "nodes": nodes,
    }


def _offsets(node: dict[str, Any], began: datetime | None) -> None:
    """Each node's start as milliseconds after the trace began, for a waterfall."""
    start = _when(node.get("start"))
    node["offset_ms"] = _ms_between(began, start) if began and start else None
    for child in node.get("children") or []:
        _offsets(child, began)


def _unique(rows: list[Any], key: str) -> list[Any]:
    seen: set[Any] = set()
    kept = []
    for row in rows:
        value = getattr(row, key)
        if value not in seen:
            seen.add(value)
            kept.append(row)
    return kept


__all__ = ["SERVICES", "TraceNotFound", "counts", "failures", "split_error", "top", "trace"]
