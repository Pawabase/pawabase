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

from tortoise.functions import Count

from nesto.container import Nesto
from nesto.delivery.mail.models import MailLog
from nesto.observe import feeds, registry
from nesto.observe.feeds import Row
from nesto.observe.requests.models import RequestLog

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


def _belongs(name: str, project: str, project_ref: str) -> bool:
    """Whether environment *name* is *project*'s. Old names were ``{slug}-{environment}``; this instance's own names have no slug."""
    if name == project or name.startswith(f"{project}-"):
        return True
    return project == project_ref and "-" not in name


async def _envs(n: Nesto, env: str | None = None, project: str | None = None) -> list[str]:
    """The environments to look in: the one named, or all of them, or those of one project."""
    names = [env] if env else list(await registry.environments(n))
    if project:
        names = [name for name in names if _belongs(name, project, n.settings.project_ref)]
    return names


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
        "env": row["env"],
        "title": f"{row['event']} → {row.get('endpoint') or 'webhook'}",
        "status": row["status"],
        "kind": kind or (f"HTTP {status}" if status else "DeliveryFailed"),
        "message": message
        or (f"The endpoint answered {status}." if status else "The delivery failed."),
        "step": f"attempt {row.get('attempts') or 1} to {row.get('url')}",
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


REQUEST_COLUMNS = ("id", "request_id", "env", "method", "path", "route", "status", "error", "notes", "started_at", "duration_ms", "updated_at")
MAIL_COLUMNS = ("id", "env", "to", "subject", "template", "status", "error", "source", "attempts", "created_at", "updated_at")


async def with_addresses(n: Nesto, env: str, deliveries: list[Row]) -> list[Row]:
    """Deliveries with their webhook's URL (``url``)."""
    if any(not row.url for row in deliveries):
        urls = {hook.name: hook.url for hook in await feeds.or_empty(feeds.rows(n, env, "webhooks"), set())}
        for row in deliveries:
            row["url"] = row.url or urls.get(row.endpoint)
    return deliveries


async def failed_work(n: Nesto, env: str, down: set[str], *, since: datetime | None = None, updated_since: datetime | None = None) -> dict[str, list[Row]]:
    """hustl's failed jobs, flow runs and deliveries. A job whose flow run failed is left out: the run names the step that broke."""
    when = {"since": since, "updated_since": updated_since}
    flows = await feeds.or_empty(feeds.rows(n, env, "flow_runs", status="failed", **when), down)
    jobs = await feeds.or_empty(feeds.rows(n, env, "jobs", status="failed", **when), down)
    hooks = await feeds.or_empty(feeds.rows(n, env, "webhook_deliveries", status="failed", **when), down)
    ran_flows = {run.job_id for run in flows if run.job_id}
    return {"jobs": [job for job in jobs if job.id not in ran_flows], "flows": flows, "webhooks": await with_addresses(n, env, hooks)}


async def failures(
    n: Nesto,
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
    contains it. Failures of a queued flow job are shown once, as the flow run (it says which step broke). ``unavailable`` names services
    that could not be read.
    """
    minutes = max(1, min(int(minutes or 60), MAX_MINUTES))
    limit = max(1, min(int(limit or 100), MAX_LIMIT))
    wanted = [s for s in (services or SERVICES) if s in SERVICES]
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    newer = _when(after)
    if newer is not None and newer > since:
        since = newer
    envs = await _envs(n, env, project)
    found: list[dict[str, Any]] = []
    counts = dict.fromkeys(SERVICES, 0)
    down: set[str] = set()
    requests = RequestLog.filter(env__in=envs, status__gte=500, started_at__gt=since.astimezone(UTC).isoformat())
    mails = MailLog.filter(env__in=envs, status="failed", created_at__gt=since)
    counts["api"], counts["mail"] = await requests.count(), await mails.count()
    if query:
        requests, mails = requests.filter(error__icontains=query), mails.filter(error__icontains=query)
    if "api" in wanted:
        found += [_request_failure(r) for r in await requests.order_by("-started_at").limit(limit).values(*REQUEST_COLUMNS)]
    if "mail" in wanted:
        found += [_mail_failure(r) for r in await mails.order_by("-created_at").limit(limit).values(*MAIL_COLUMNS)]
    for name in envs:
        work = await failed_work(n, name, down, since=since)
        for service, rows in work.items():
            counts[service] += len(rows)
            if service not in wanted:
                continue
            kept = [row for row in rows if not query or query.lower() in str(row.error or "").lower()][:limit]
            found += [SHAPE[service](row) for row in (await feeds.in_full(n, name, kept) if service == "flows" else kept)]
    found.sort(key=lambda f: f["at"] or "", reverse=True)
    found = found[:limit]
    for item in found:
        item["project"] = n.settings.project_ref
    return {"data": found, "window_minutes": minutes, "counts": counts, "unavailable": sorted(down)}


async def top(n: Nesto, *, minutes: int = 60, env: str | None = None, project: str | None = None, limit: int = 10) -> list[dict[str, Any]]:
    """The failures that repeat most in the window, grouped by service, environment and what failed: where to look first."""
    since = datetime.now(UTC) - timedelta(minutes=max(1, min(int(minutes or 60), MAX_MINUTES)))
    envs = await _envs(n, env, project)
    groups: dict[tuple[str, str, str], int] = {}
    for row in (
        await RequestLog.filter(env__in=envs, status__gte=500, started_at__gt=since.isoformat())
        .annotate(n=Count("id"))
        .group_by("env", "route", "status")
        .values("env", "route", "status", "n")
    ):
        groups[("api", row["env"], f"{row['route']} → {row['status']}")] = int(row["n"])
    down: set[str] = set()
    for name in envs:
        work = await failed_work(n, name, down, since=since)
        for service, what in (("flows", lambda r: f"flow {r.flow}"), ("jobs", lambda r: f"{r.job} → {r.target}")):
            for row in work[service]:
                key = (service, name, what(row))
                groups[key] = groups.get(key, 0) + 1
    ranked = sorted(groups.items(), key=lambda item: item[1], reverse=True)[:limit]
    return [{"service": s, "env": e, "what": w, "count": c, "project": n.settings.project_ref} for (s, e, w), c in ranked]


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


def _flow_node(row: Row) -> dict[str, Any]:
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


def _job_node(row: Row) -> dict[str, Any]:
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


def _waited(row: Row) -> float | None:
    """How long a job sat in the queue before a worker took it (never below zero: the worker's clock and the database's can differ a little)."""
    waited = _ms_between(_when(row.created_at), _when(row.started_at))
    return None if waited is None else max(0.0, waited)


def _event_node(row: Row) -> dict[str, Any]:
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


def _delivery_node(row: Row) -> dict[str, Any]:
    return _node(
        id=f"webhook:{row.id}",
        service="webhooks",
        env=row.env,
        name=f"{row.event} → {row.endpoint or 'webhook'}",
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
            "url": row.url,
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


class _Story:
    """Everything connected to one reference, gathered from one environment."""

    def __init__(self, n: Nesto, env: str) -> None:
        self.n, self.env = n, env
        self.request_id: str | None = None
        self.requests: list[RequestLog] = []
        self.mails: list[MailLog] = []
        self.rows: dict[str, dict[str, Row]] = {"events": {}, "jobs": {}, "flow_runs": {}, "webhook_deliveries": {}}
        self.down: set[str] = set()

    def keep(self, kind: str, rows: list[Row | None]) -> None:
        for row in rows:
            if row is not None:
                self.rows[kind].setdefault(row.event_id if kind == "events" else row.id, row)

    async def one(self, kind: str, key: str | None) -> Row | None:
        if not key:
            return None
        try:
            return await feeds.one(self.n, self.env, kind, key)
        except feeds.SourceDown as exc:
            self.down.add(exc.service)
            return None

    async def some(self, kind: str, **fields: Any) -> list[Row]:
        return await feeds.or_empty(feeds.rows(self.n, self.env, kind, cap=MAX_PER_KIND, **fields), self.down)

    async def find(self, ref: str) -> bool:
        """Read what *ref* names, and the request it started from (none when it was not started by a request)."""
        kind, _, value = ref.partition(":") if ":" in ref else ("", "", ref)
        if kind == "request":
            row = await RequestLog.get_or_none(id=value, env=self.env)
            self.request_id = row.request_id if row else None
            return row is not None
        if kind == "mail":
            self.mails = await MailLog.filter(id=value, env=self.env)
            return bool(self.mails)
        if not kind and await RequestLog.filter(request_id=value, env=self.env).exists():
            self.request_id = value
            return True
        if kind in ("job", "") and (job := await self.one("jobs", value)):
            self.keep("jobs", [job])
            self.request_id = job.request_id
            return True
        if kind in ("flow", "") and (flow := await self.one("flow_runs", value)):
            self.keep("flow_runs", [flow])
            job = await self.one("jobs", flow.job_id)
            self.keep("jobs", [job])
            self.request_id = flow.request_id or (job.request_id if job else None)
            return True
        if kind == "event" and (event := await self.one("events", value)):
            self.keep("events", [event])
            self.request_id = event.request_id
            return True
        if kind == "webhook":
            delivery = next((row for row in await feeds.or_empty(feeds.rows(self.n, self.env, "webhook_deliveries"), self.down) if row.id == value), None)
            if delivery is None:
                return False
            self.keep("webhook_deliveries", [delivery])
            event = await self.one("events", delivery.event_id)
            self.keep("events", [event])
            self.request_id = event.request_id if event else None
            return True
        if not kind:
            self.keep("jobs", await self.some("jobs", request_id=value))
            self.keep("events", await self.some("events", request_id=value))
            self.request_id = value if self.rows["jobs"] or self.rows["events"] else None
            return self.request_id is not None
        return False

    async def gather(self) -> None:
        """Follow the shared ids: the request to its events, jobs and runs, a job to its run, an event to its deliveries."""
        if self.request_id:
            self.requests = await RequestLog.filter(request_id=self.request_id, env=self.env).order_by("started_at").limit(MAX_PER_KIND)
            for kind in ("events", "jobs", "flow_runs"):
                self.keep(kind, await self.some(kind, request_id=self.request_id))
        began = self.began()
        if jobs := tuple(self.rows["jobs"]):
            for job_id in jobs if len(jobs) <= 5 else ():
                self.keep("flow_runs", await self.some("flow_runs", job_id=job_id, since=began))
            if len(jobs) > 5:
                self.keep("flow_runs", await self.some("flow_runs", job_id=jobs, since=began))
        for flow in list(self.rows["flow_runs"].values()):
            if flow.job_id and flow.job_id not in self.rows["jobs"]:
                self.keep("jobs", [await self.one("jobs", flow.job_id)])
        if events := tuple(self.rows["events"]):
            self.keep("webhook_deliveries", await self.some("webhook_deliveries", event_id=events if len(events) > 1 else events[0], since=began))
        full = await feeds.in_full(self.n, self.env, list(self.rows["flow_runs"].values()))
        self.rows["flow_runs"] = {run.id: run for run in full}
        await with_addresses(self.n, self.env, list(self.rows["webhook_deliveries"].values()))

    def began(self) -> datetime | None:
        """Before anything found so far: what follows from it is not older, so nothing older is read."""
        times = [_when(r.started_at) for r in self.requests] + [row.created_at for rows in self.rows.values() for row in rows.values()]
        earliest = min((t for t in times if t), default=None)
        return earliest - timedelta(minutes=5) if earliest else None


async def trace(n: Nesto, ref: str, *, env: str | None = None) -> dict[str, Any]:
    """Everything connected to ``ref``, as a timeline. Raises :class:`TraceNotFound` when nothing matches.

    The answer is ``{"id", "request_id", "started_at", "duration_ms", "status", "failed", "envs", "projects", "nodes"}``: ``nodes`` are the
    request(s), events, jobs, flow runs, deliveries and mail involved, each with its start, duration, status, error (kind, message, the step,
    a traceback when one was kept), detail and children (a request's spans, a flow's steps), ordered by when they started. ``env`` is where
    to look; without it every environment is tried.
    """
    ref = (ref or "").strip()
    story = None
    for name in await _envs(n, env) if ref else []:
        story = _Story(n, name)
        if await story.find(ref):
            break
        story = None
    if story is None:
        raise TraceNotFound(ref)
    await story.gather()
    request_id = story.request_id
    project = n.settings.project_ref
    nodes = (
        [_request_node(r) for r in story.requests]
        + [_event_node(e) for e in story.rows["events"].values()]
        + [_job_node(j) for j in story.rows["jobs"].values()]
        + [_flow_node(f) for f in story.rows["flow_runs"].values()]
        + [_delivery_node(d) for d in story.rows["webhook_deliveries"].values()]
        + [_mail_node(m) for m in story.mails]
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
        "projects": [project],
        "unavailable": sorted(story.down),
        "nodes": nodes,
    }


def _offsets(node: dict[str, Any], began: datetime | None) -> None:
    """Each node's start as milliseconds after the trace began, for a waterfall."""
    start = _when(node.get("start"))
    node["offset_ms"] = _ms_between(began, start) if began and start else None
    for child in node.get("children") or []:
        _offsets(child, began)


__all__ = ["SERVICES", "TraceNotFound", "failures", "split_error", "top", "trace"]
