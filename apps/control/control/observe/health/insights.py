"""Metrics you can ask for by name, and logs you can search: what alarms watch and log search reads.

Everything here reads what the platform already records; nothing writes. A metric is one number over a window of time (``requests`` in the last hour).
"""

from __future__ import annotations

import fnmatch
import shlex
from datetime import UTC, datetime, timedelta
from typing import Any

from tortoise.expressions import Q

from control.container import Control
from control.delivery.secrets.models import Secret
from control.observe import feeds, mail
from control.observe.activity.models import ActivityEvent
from control.observe.common import aware
from control.observe.requests import areas
from control.observe.requests.ingest import REQUESTS_METRIC
from control.observe.requests.models import MetricCounter, RequestLog

ROW_CAP = 20000


def _spec(label: str, unit: str, description: str, *, instant: bool = False) -> dict[str, Any]:
    return {"label": label, "unit": unit, "description": description, "instant": instant}


#: Every metric by name. ``instant`` ones describe right now and have no history to chart.
METRICS: dict[str, dict[str, Any]] = {
    "requests": _spec("Requests", "count", "Requests that reached the gateway."),
    "errors_5xx": _spec("Server errors", "count", "Responses with a 5xx status."),
    "errors_4xx": _spec("Client errors", "count", "Responses with a 4xx status."),
    "error_rate": _spec("Error rate", "%", "Share of requests that were 5xx."),
    "latency_avg": _spec("Latency, average", "ms", "Average time to answer a request."),
    "latency_p95": _spec(
        "Latency, 95th percentile", "ms", "Time under which 95% of requests were answered."
    ),
    "jobs_failed": _spec("Failed background work", "count", "Runs started by an event, a schedule or the queue that failed for good."),
    "job_failure_rate": _spec("Background failure rate", "%", "Share of finished background work that failed."),
    "jobs_waiting": _spec(
        "Work waiting", "count", "Background work queued or waiting to be tried again, right now.", instant=True
    ),
    "function_runs": _spec("Function runs", "count", "Times a function ran."),
    "function_failures": _spec("Failed function runs", "count", "Function runs that failed."),
    "events": _spec("Events", "count", "Events published."),
    "mail_sent": _spec("Mail sent", "count", "Messages handed to the mail provider."),
    "mail_failed": _spec("Mail failed", "count", "Messages the provider refused."),
    "webhook_failures": _spec(
        "Failed webhook deliveries", "count", "Outbound deliveries that gave up."
    ),
    "secrets_due": _spec(
        "Secrets due for rotation",
        "count",
        "Secrets older than their rotation reminder.",
        instant=True,
    ),
}
#: What alarms made before functions replaced flows watch, and what they watch now.
RENAMED = {"flow_runs": "function_runs", "flow_failures": "function_failures"}


def spec_of(metric: str) -> dict[str, Any]:
    """What is said about *metric*, also when an alarm still watches one that is gone."""
    return METRICS.get(RENAMED.get(metric, metric)) or _spec(metric, "count", "This is no longer measured.")


def percentile(values: list[float], fraction: float) -> float | None:
    ordered = sorted(value for value in values if value is not None)
    return round(ordered[min(len(ordered) - 1, int(len(ordered) * fraction))], 2) if ordered else None


def aware_now() -> datetime:
    return datetime.now(UTC)


async def _requests(metric: str, start: datetime) -> float | None:
    """The metrics made from the per-minute request counters."""
    rows = await MetricCounter.filter(name=REQUESTS_METRIC, window__gte=start).values("tags", "value", "count")
    total = sum(row["count"] for row in rows)
    if metric == "latency_avg":
        return round(sum(row["value"] for row in rows) / total, 2) if total else None
    if metric == "requests":
        return float(total)
    failed = sum(row["count"] for row in rows if ("status=4xx" if metric == "errors_4xx" else "status=5xx") in row["tags"])
    if metric == "error_rate":
        return round(failed / total * 100, 2) if total else None
    return float(failed)


async def _functions(n: Control, metric: str, minutes: int) -> float | None:
    told = await feeds.functions_lately(n, minutes)
    work = told["work"]
    if metric == "job_failure_rate":
        return round(work["failed"] / work["finished"] * 100, 2) if work["finished"] else None
    return float({
        "function_runs": told["runs"]["total"], "function_failures": told["runs"]["failed"], "jobs_failed": work["failed"], "jobs_waiting": work["waiting"],
        "webhook_failures": told["deliveries"]["failed"],
    }[metric])  # fmt: skip


async def _secrets_due() -> float:
    now = aware_now()
    held = [(secret.rotated_at or secret.created_at, secret.rotate_every_days) for secret in await Secret.all()]
    return float(sum(1 for since, days in held if days and since and (now - aware(since)).days >= days))


async def value(n: Control, metric: str, minutes: int) -> float | None:
    """One number for the last ``minutes``: the count, average, rate or percentile the metric means. ``None`` when there is nothing to tell it from."""
    start = aware_now() - timedelta(minutes=minutes)
    metric = RENAMED.get(metric, metric)
    if metric in ("requests", "errors_5xx", "errors_4xx", "error_rate", "latency_avg"):
        return await _requests(metric, start)
    if metric == "latency_p95":
        times = await RequestLog.filter(started_at__gte=start.isoformat()).order_by("-id").limit(ROW_CAP).values_list("duration_ms", flat=True)
        return percentile(list(times), 0.95)
    if metric == "events":
        return float(await ActivityEvent.filter(occurred_at__gte=start).count())
    if metric in ("mail_sent", "mail_failed"):
        return float((await mail.summary(n, start)).by_status.get(metric.removeprefix("mail_"), 0))
    if metric == "secrets_due":
        return await _secrets_due()
    return await _functions(n, metric, minutes) if metric in METRICS else None


# ── logs ─────────────────────────────────────────────────────────────────

FIELDS = ("level", "source", "status", "route", "user", "ip", "method", "request", "area")
#: Other names a field can be typed as. ``service:auth`` reads as ``area:auth``.
ALIASES = {"service": "area"}


def parse_query(text: str) -> dict[str, Any]:
    """``level:error source:access "timed out" -healthcheck`` into filters and terms."""
    filters: dict[str, str] = {}
    terms: list[str] = []
    excluded: list[str] = []
    try:
        tokens = shlex.split(text or "")
    except ValueError:
        tokens = (text or "").split()
    for token in tokens:
        negative = token.startswith("-") and len(token) > 1
        body = token[1:] if negative else token
        name, sep, rest = body.partition(":")
        name = ALIASES.get(name.lower(), name.lower())
        if sep and name in FIELDS and rest and not negative:
            filters[name] = rest.lower()
        elif negative:
            excluded.append(body.lower())
        else:
            terms.append(body.lower())
    return {"filters": filters, "terms": terms, "excluded": excluded}


def _level_of_status(status: int) -> str:
    return "error" if status >= 500 else "warning" if status >= 400 else "info"


def _matches(entry: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, wanted in query["filters"].items():
        have = str(entry.get(key, "")).lower()
        if key == "status" and wanted.endswith("xx"):
            if not have.startswith(wanted[0]):
                return False
        elif key in ("source", "route", "user") and ("*" in wanted):
            if not fnmatch.fnmatch(have, wanted):
                return False
        elif key in ("source", "route", "user"):
            if wanted not in have:
                return False
        elif have != wanted:
            return False
    haystack = " ".join(
        str(entry.get(k, ""))
        for k in ("message", "source", "route", "user", "ip", "path", "request")
    ).lower()
    return all(t in haystack for t in query["terms"]) and not any(
        x in haystack for x in query["excluded"]
    )


async def search_logs(
    n: Control, minutes: int, text: str, limit: int, *, after: datetime | None = None
) -> dict[str, Any]:
    """Application logs and access logs from the last ``minutes`` that match a query, newest first."""
    query = parse_query(text)
    start = after or (aware_now() - timedelta(minutes=minutes))
    area = query["filters"].get("area")
    entries: list[dict[str, Any]] = []
    requests = RequestLog.filter(started_at__gte=start.isoformat())
    if area:
        # Narrowed in the database by path prefix, so the 5,000-row window is spent on this area's requests.
        starts = areas.prefixes(area) or ["\uffff"]  # an unknown area matches nothing; Postgres keeps no NUL in text
        within = Q(path__startswith=starts[0]) | Q(path=starts[0].rstrip("/"))
        for prefix in starts[1:]:
            within |= Q(path__startswith=prefix) | Q(path=prefix.rstrip("/"))
        requests = requests.filter(within)
    for row in await requests.order_by("-id").limit(5000):
        row_area = areas.area_of(row.path)
        entries.append(
            {
                "at": row.started_at,
                "level": _level_of_status(row.status),
                "message": f"{row.method} {row.path} {row.status} {round(row.duration_ms)}ms"
                + (f" {row.error}" if row.error else ""),
                "source": "access",
                "area": row_area,
                "status": row.status,
                "method": row.method,
                "route": row.route or "",
                "user": row.user or "",
                "ip": row.ip or "",
                "path": row.path,
                "request": row.request_id,
            }
        )
        for item in (row.notes or {}).get("logs", []):
            entry = dict(item) if isinstance(item, dict) else {"message": str(item)}
            entries.append(
                {
                    "at": str(entry.get("timestamp") or entry.get("at") or row.started_at),
                    "level": str(entry.get("level") or "info").lower(),
                    "message": str(entry.get("message", "")),
                    "source": "request",
                    "area": row_area,
                    "route": row.route or "",
                    "request": row.request_id,
                }
            )
    seen: set[tuple[str, str, str]] = set()
    kept = []
    for entry in sorted(entries, key=lambda e: e["at"], reverse=True):
        key = (entry["at"], entry["level"], entry["message"])
        if key in seen or not _matches(entry, query):
            continue
        seen.add(key)
        kept.append(entry)
    counts: dict[str, int] = {}
    for entry in kept:
        counts[entry["level"]] = counts.get(entry["level"], 0) + 1
    return {"data": kept[:limit], "matched": len(kept), "levels": counts, "query": query}
