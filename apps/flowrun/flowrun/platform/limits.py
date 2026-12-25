"""The project's plan limits (the old ``projects/quotas.py``), read from ``project_limits`` in idhub's settings.

A limit that is absent (or 0) is no limit. Monthly counts live in ``pb_usage_counters``, changed by atomic increments.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from tortoise.expressions import F

from flowrun.definitions.models import UsageCounter
from flowrun.jobs.models import JobRun
from flowrun.platform.errors import QuotaExceeded

MONTHLY = {"max_flow_runs_per_month": "flow_runs"}


def period() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


async def used(state: Any, limit: str) -> int:
    row = await UsageCounter.get_or_none(project_id=state.project_id, metric=MONTHLY[limit], period=period())
    return row.value if row else 0


async def refuse_if_used_up(state: Any, limit: str, *, waiting: int = 0) -> None:
    """Refuse one more once a monthly *limit* is used up. *waiting* are counted but not written yet."""
    allowed = state.limit(limit)
    if allowed and (count := await used(state, limit) + waiting) >= allowed:
        raise QuotaExceeded(limit, allowed, count)


async def add(project_id: str, metric: str, month: str, amount: int) -> None:
    """Add *amount* to a monthly count."""
    row = UsageCounter.filter(project_id=project_id, metric=metric, period=month)
    if not await row.update(value=F("value") + amount):
        await UsageCounter.get_or_create(project_id=project_id, metric=metric, period=month, defaults={"value": 0})
        await row.update(value=F("value") + amount)


async def exhausted(state: Any, limit: str) -> tuple[int, int] | None:
    """``(allowed, used)`` when a monthly limit is used up, else ``None``."""
    allowed = state.limit(limit)
    if not allowed:
        return None
    count = await used(state, limit)
    return (allowed, count) if count >= allowed else None


async def check_count(state: Any, limit: str, model: Any = None, **lookup: Any) -> None:
    """Refuse one more of a counted thing (``max_queued_jobs``, ``max_webhooks``…) when the plan's allowance is reached."""
    allowed = state.limit(limit)
    if not allowed:
        return
    if limit == "max_queued_jobs":
        count = await JobRun.filter(status__in=["queued", "retrying"]).count()
    else:
        count = await model.filter(**lookup).count()
    if count >= allowed:
        raise QuotaExceeded(limit, allowed, count)
