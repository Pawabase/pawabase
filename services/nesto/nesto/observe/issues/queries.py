"""Reading issues: the list Studio shows, one issue in full, its occurrences over time, and the story behind one occurrence."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from tortoise.expressions import Q
from tortoise.functions import Count

from nesto.container import Nesto
from nesto.observe.issues import views
from nesto.observe.issues.errors import IssueNotFound
from nesto.observe.issues.models import Issue, IssueOccurrence
from nesto.observe.traces import service as traces

Sort = Literal["last_seen", "first_seen", "count"]
SORTS: dict[str, str] = {"last_seen": "-last_seen", "first_seen": "-first_seen", "count": "-count"}
MAX_PER_PAGE = 100
#: The histogram's two views: the last day by hour, the last two weeks by day.
RANGES = {"24h": (timedelta(hours=24), timedelta(hours=1)), "14d": (timedelta(days=14), timedelta(days=1))}
#: Most occurrences read to draw a histogram; past this the busiest buckets are shown at least this full.
HISTOGRAM_ROWS = 20000


async def _last_day(ids: list[str], now: datetime) -> dict[str, int]:
    if not ids:
        return {}
    rows = await (
        IssueOccurrence.filter(issue_id__in=ids, at__gte=now - timedelta(hours=24))
        .annotate(n=Count("id"))
        .group_by("issue_id")
        .values("issue_id", "n")
    )
    return {row["issue_id"]: row["n"] for row in rows}


async def list_issues(
    env: str,
    *,
    status: str | None = "unresolved",
    service: str | None = None,
    query: str | None = None,
    assignee: str | None = None,
    sort: str = "last_seen",
    page: int = 1,
    per_page: int = 25,
    now: datetime | None = None,
) -> dict[str, Any]:
    """One page of an environment's issues, with how many are in each status (for the tabs) and each one's last 24 hours."""
    now = now or datetime.now(UTC)
    per_page = max(1, min(int(per_page or 25), MAX_PER_PAGE))
    page = max(1, int(page or 1))
    scope = Issue.filter(env=env)
    if service:
        scope = scope.filter(service=service)
    if query:
        scope = scope.filter(Q(title__icontains=query) | Q(culprit__icontains=query) | Q(message__icontains=query))
    if assignee:
        scope = scope.filter(assignee=assignee)
    counts = {
        row["status"]: row["n"]
        for row in await scope.annotate(n=Count("id")).group_by("status").values("status", "n")
    }
    rows = scope.filter(status=status) if status else scope
    total = await rows.count()
    found = await rows.order_by(SORTS.get(sort, "-last_seen"), "-id").offset((page - 1) * per_page).limit(per_page)
    day = await _last_day([r.id for r in found], now)
    return {
        "data": [views.issue(r, last_24h=day.get(r.id, 0)) for r in found],
        "total": total,
        "page": page,
        "per_page": per_page,
        "counts": {s: counts.get(s, 0) for s in ("unresolved", "resolved", "ignored")},
    }


async def get(env: str, issue_id: str) -> Issue:
    found = await Issue.get_or_none(id=issue_id, env=env)
    if found is None:
        raise IssueNotFound(issue_id)
    return found


def _bucket(at: datetime, step: timedelta) -> datetime:
    at = at if at.tzinfo else at.replace(tzinfo=UTC)
    if step >= timedelta(days=1):
        return at.replace(hour=0, minute=0, second=0, microsecond=0)
    return at.replace(minute=0, second=0, microsecond=0)


async def histogram(issue_id: str, span: str = "24h", *, now: datetime | None = None) -> list[dict[str, Any]]:
    """Occurrences per hour (``24h``) or per day (``14d``), every bucket present, oldest first."""
    now = now or datetime.now(UTC)
    window, step = RANGES.get(span, RANGES["24h"])
    since = now - window
    times = await (
        IssueOccurrence.filter(issue_id=issue_id, at__gte=since).order_by("-at").limit(HISTOGRAM_ROWS).values_list("at", flat=True)
    )
    first = _bucket(since, step) + step
    counts: dict[datetime, int] = {}
    for at in times:
        key = max(_bucket(at, step), first)  # the window's partial first hour (or day) is counted in its first bar
        counts[key] = counts.get(key, 0) + 1
    buckets = []
    cursor = first
    end = _bucket(now, step)
    while cursor <= end:
        buckets.append({"at": views.iso(cursor), "count": counts.get(cursor, 0)})
        cursor += step
    return buckets


async def detail(env: str, issue_id: str, *, now: datetime | None = None) -> dict[str, Any]:
    """One issue with its last 24 hours by hour, its last two weeks by day, and its most recent occurrences."""
    issue = await get(env, issue_id)
    recent = await IssueOccurrence.filter(issue_id=issue.id).order_by("-at").limit(20)
    day = await _last_day([issue.id], now or datetime.now(UTC))
    return {
        **views.issue(issue, last_24h=day.get(issue.id, 0)),
        "histogram": {"24h": await histogram(issue.id, "24h", now=now), "14d": await histogram(issue.id, "14d", now=now)},
        "recent": [views.occurrence(o) for o in recent],
    }


async def occurrences(env: str, issue_id: str, *, before: str | None = None, limit: int = 50) -> dict[str, Any]:
    """Occurrences newest first, a page at a time (``before``: the ``at`` of the last one already shown)."""
    issue = await get(env, issue_id)
    rows = IssueOccurrence.filter(issue_id=issue.id)
    if before:
        try:
            rows = rows.filter(at__lt=datetime.fromisoformat(before.replace("Z", "+00:00")))
        except ValueError as error:
            raise ValueError("before must be an ISO 8601 time") from error
    limit = max(1, min(int(limit or 50), 200))
    found = await rows.order_by("-at").limit(limit)
    return {"data": [views.occurrence(o) for o in found], "more": len(found) == limit}


async def story(n: Nesto, env: str, issue_id: str, occurrence_id: str) -> dict[str, Any]:
    """The whole story behind one occurrence: the request, the jobs, flows, events, deliveries and mail connected to it."""
    issue = await get(env, issue_id)
    found = await IssueOccurrence.get_or_none(id=occurrence_id, issue_id=issue.id)
    if found is None or not found.trace:
        raise IssueNotFound(occurrence_id)
    try:
        return await traces.trace(n, found.trace, env=env)
    except traces.TraceNotFound as error:
        raise IssueNotFound(occurrence_id) from error
