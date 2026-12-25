"""The advisor: what the people who build on an environment should know about it, in their terms.

It answers "is my application healthy, and am I about to hit a limit?": requests failing, background work failing,
webhooks and mail not getting through, and usage close to a limit. It deliberately says nothing about Pawabase's own
processes (workers, the scheduler, queue plumbing); those belong to whoever operates the installation and are reported in
Observability's system view.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from control.container import Control
from control.observe import feeds, mail, registry
from control.observe.requests.models import RequestLog


def month(now: datetime | None = None) -> tuple[str, datetime]:
    now = now or datetime.now(UTC)
    return now.strftime("%Y-%m"), datetime(now.year, now.month, 1, tzinfo=UTC)


async def count_rows(n: Control, service: str, path: str) -> int:
    """How many rows a list of another service holds: its ``total``, else the rows it sent."""
    answer = await feeds.ask(n, service, path, params={"limit": "1"})
    if isinstance(answer, dict) and isinstance(answer.get("total"), int):
        return answer["total"]
    answer = await feeds.ask(n, service, path, params={"limit": "1000"})  # a list that does not count itself: read it
    if isinstance(answer, dict) and isinstance(answer.get("total"), int):
        return answer["total"]
    data = answer.get("data") if isinstance(answer, dict) else answer
    return len(data or [])


logger = logging.getLogger("pawabase.api.advisor")

#: How close to a limit is worth a mention, and when it is urgent.
NEAR = 0.8
AT = 1.0


def _finding(severity: str, area: str, title: str, message: str, page: str) -> dict[str, str]:
    return {"severity": severity, "area": area, "title": title, "message": message, "page": page}


def _rate(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def _limit_entry(
    key: str, label: str, used: int | None, limit: int | None, page: str
) -> dict[str, Any] | None:
    if not limit or used is None:
        return None
    return {
        "key": key,
        "label": label,
        "used": used,
        "limit": limit,
        "percent": round(100 * used / limit, 1),
        "page": page,
    }


async def _limits(n: Control) -> list[dict[str, Any]]:
    """Usage against every limit this environment runs under: its own settings, and its project's plan."""
    own = (await registry.settings(n)).get("limits") or {}
    keys = await count_rows(n, "idhub", "/platform/v1/keys")
    users = await count_rows(n, "idhub", "/admin/v1/users")
    found = [
        _limit_entry("api_keys", "API keys", keys, own.get("MAX_API_KEYS_PER_ENVIRONMENT"), "keys"),
        _limit_entry("users", "Users", users, own.get("MAX_USERS"), "users"),
    ]
    plan = await registry.limits(n)
    if plan:
        found.append(_limit_entry("plan_users", "Users (plan)", users, plan.get("max_active_users"), "users"))
        found.append(_limit_entry("plan_api_keys", "API keys (plan)", keys, plan.get("max_api_keys"), "keys"))
        if plan.get("max_flow_runs_per_month"):
            runs = int((await feeds.job_metrics(n, 60)).get("flows", {}).get("this_month") or 0)
            found.append(_limit_entry("plan_flow_runs", "Flow runs this month", runs, plan.get("max_flow_runs_per_month"), "flows"))
    return [entry for entry in found if entry]


async def _requests(since: datetime, window: str) -> list[dict[str, str]]:
    """The API the application's users call."""
    found: list[dict[str, str]] = []
    requests = RequestLog.filter(started_at__gte=since.isoformat())
    total = await requests.count()
    if total >= 20:
        failed = await requests.filter(status__gte=500).count()
        limited = await requests.filter(status=429).count()
        rate = _rate(failed, total)
        if rate >= 0.05:
            found.append(
                _finding(
                    "critical" if rate >= 0.2 else "warning",
                    "requests",
                    "Requests are failing",
                    f"{rate:.0%} of {total:,} requests in {window} ended in a server error.",
                    "observability#errors",
                )
            )
        if limited >= 10:
            found.append(
                _finding(
                    "warning",
                    "requests",
                    "Requests are being rate limited",
                    f"{limited:,} requests in {window} were refused with 429 Too Many Requests.",
                    "observability#requests",
                )
            )
    return found


async def _system(n: Control, minutes: int, window: str) -> list[dict[str, str]]:
    """Background work, flows, webhooks and mail, from the counts flowrun keeps (one small request), not from every row."""
    found: list[dict[str, str]] = []
    report = await feeds.job_metrics(n, minutes)
    jobs = report["jobs"]
    if jobs["total"] >= 5 and jobs["failure_rate"] is not None and jobs["failure_rate"] >= 0.1:
        failed_rate = jobs["failure_rate"]
        found.append(
            _finding(
                "critical" if failed_rate >= 0.3 else "warning",
                "jobs",
                "Background jobs are failing",
                f"{failed_rate:.0%} of {jobs['total']:,} jobs in {window} failed.",
                "jobs",
            )
        )
    flow_status = report["flows"]["by_status"]
    runs, failed = sum(flow_status.values()), flow_status.get("failed", 0)
    if runs >= 5 and _rate(failed, runs) >= 0.1:
        found.append(_finding("warning", "flows", "Flows are failing", f"{failed:,} of {runs:,} flow runs in {window} failed.", "flows"))
    for schedule in await feeds.rows(n, "schedules"):
        if schedule.enabled and schedule.last_status == "failed":
            found.append(_finding("warning", "schedules", "A schedule failed", f"Schedule {schedule.name} failed on its last run.", "schedules"))
    for endpoint in report["webhooks"].get("by_endpoint", []):
        if endpoint["total"] >= 3 and _rate(endpoint["failed"], endpoint["total"]) >= 0.5:
            found.append(
                _finding(
                    "warning",
                    "webhooks",
                    "A webhook is not being delivered",
                    f"{endpoint['endpoint']} failed {endpoint['failed']:,} of {endpoint['total']:,} deliveries in {window}.",
                    "webhooks",
                )
            )
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    try:
        sent = (await mail.summary(n, since)).by_status
    except feeds.SourceDown:
        sent = {}
    mail_failed = sent.get("failed", 0) + sent.get("bounced", 0)
    if mail_failed:
        found.append(_finding("warning", "mail", "Email is not arriving", f"{mail_failed:,} emails failed or bounced in {window}.", "mail"))
    return found


def _limit_findings(limits: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Usage close to, or at, what the environment or its plan allows."""
    found: list[dict[str, str]] = []
    for entry in limits:
        share = entry["used"] / entry["limit"]
        if share >= AT:
            found.append(
                _finding(
                    "critical",
                    "limits",
                    f"{entry['label']} limit reached",
                    f"{entry['used']:,} of {entry['limit']:,} used. New ones will be refused until the limit is raised.",
                    entry["page"],
                )
            )
        elif share >= NEAR:
            found.append(
                _finding(
                    "warning",
                    "limits",
                    f"{entry['label']} close to the limit",
                    f"{entry['used']:,} of {entry['limit']:,} used ({share:.0%}).",
                    entry["page"],
                )
            )
    return found


async def _skipped_schedules(n: Control) -> list[dict[str, str]]:
    """Schedules whose runs are being skipped this month because the project's flow runs are used up (see the scheduler)."""
    _, start = month()
    names = [row.name for row in await feeds.rows(n, "schedules", last_status="limit") if row.last_run_at and row.last_run_at >= start]
    if not names:
        return []
    shown = ", ".join(sorted(names)[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
    return [
        _finding(
            "warning",
            "schedules",
            f"{len(names)} schedule{'s' if len(names) != 1 else ''} skipping runs",
            f"{shown}: this month's flow runs are used up, so scheduled runs are skipped. They start again on their own "
            "next month, or as soon as the project's allowance grows.",
            "schedules",
        )
    ]


def _names(names: list[str]) -> str:
    shown = ", ".join(names[:3])
    return shown + (f" and {len(names) - 3} more" if len(names) > 3 else "")


async def _schema_drift(n: Control) -> list[dict[str, str]]:
    """Tables that no longer match their definition: a migration is waiting, or the table was changed behind Pawabase's back."""
    answer = await feeds.ask(n, "tablo", "/platform/v1/schema/drift")
    seen = {key: answer.get(key) or [] for key in ("pending", "missing", "external", "review")}
    found: list[dict[str, str]] = []
    waiting = seen["pending"] + seen["missing"]
    if waiting:
        found.append(
            _finding(
                "warning",
                "schema",
                f"{len(waiting)} table{'s need' if len(waiting) != 1 else ' needs'} a migration",
                f"{_names(waiting)}: the definition and the database differ. Review and apply the change in Migrations.",
                "history",
            )
        )
    if seen["external"]:
        found.append(
            _finding(
                "warning",
                "schema",
                f"{len(seen['external'])} table{'s were' if len(seen['external']) != 1 else ' was'} changed outside Pawabase",
                f"{_names(seen['external'])}: the columns changed in the database itself. Accept the change, or undo it, in Migrations.",
                "history",
            )
        )
    if seen["review"]:
        found.append(
            _finding(
                "warning",
                "schema",
                f"{len(seen['review'])} migration{'s need' if len(seen['review']) != 1 else ' needs'} a careful look",
                f"{_names(seen['review'])}: the change would remove or rewrite something, so it waits for you.",
                "history",
            )
        )
    return found


_CACHE_SECONDS = 20.0
_cache: dict[int, tuple[float, dict[str, Any]]] = {}
_locks: dict[int, asyncio.Lock] = {}


async def advise(n: Control, minutes: int = 60) -> dict[str, Any]:
    """Findings for one environment over the last *minutes*, most urgent first, and its usage against its limits.

    Every open Studio tab asks once a minute, so the answer is worked out once and shared for a few seconds; callers that arrive while it is
    being worked out wait for that one answer instead of each starting their own.
    """
    lock = _locks.setdefault(minutes, asyncio.Lock())
    async with lock:
        kept = _cache.get(minutes)
        if kept and time.monotonic() - kept[0] < _CACHE_SECONDS:
            return kept[1]
        answer = await _advise(n, minutes)
        _cache[minutes] = (time.monotonic(), answer)
        return answer


async def _advise(n: Control, minutes: int) -> dict[str, Any]:
    """Each source is read on its own, all at once: one that cannot be read is named in ``unavailable`` and the rest still answer,
    so a broken table or an unreachable worker never turns the advisor into an error."""
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    window = "the last hour" if minutes == 60 else f"the last {minutes} minutes"

    async def timed(area: str, work: Any) -> Any:
        began = time.perf_counter()
        try:
            return area, await work
        except Exception:  # noqa: BLE001 - see the docstring
            logger.exception("advisor: could not read %s", area)
            return area, None
        finally:
            logger.debug("advisor %s took %.2fs", area, time.perf_counter() - began)

    results = await asyncio.gather(
        timed("requests", _requests(since, window)),
        timed("system", _system(n, minutes, window)),
        timed("schedules", _skipped_schedules(n)),
        timed("schema", _schema_drift(n)),
        timed("limits", _limits(n)),
    )
    found: list[dict[str, str]] = []
    unavailable: list[str] = []
    limits: list[dict[str, Any]] = []
    for area, value in results:
        if value is None:
            unavailable.append(area)
        elif area == "limits":
            limits = value
            found.extend(_limit_findings(limits))
        else:
            found.extend(value)

    order = {"critical": 0, "warning": 1}
    return {
        "window_minutes": minutes,
        "findings": sorted(found, key=lambda f: order[f["severity"]]),
        "limits": limits,
        "unavailable": unavailable,
    }
