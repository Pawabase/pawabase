"""The project's plan limits (the old ``projects/quotas.py``), read from ``project_limits`` in the environment's registry settings.

A limit that is absent (or 0) is no limit. Monthly counts live in ``pb_usage_counters``, changed by atomic increments.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from tortoise.expressions import F

from hustl.definitions.models import UsageCounter
from hustl.jobs.models import JobRun
from hustl.platform.errors import QuotaExceeded

MONTHLY = {"max_flow_runs_per_month": "flow_runs"}


def period() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


async def used(state: Any, limit: str) -> int:
    row = await UsageCounter.get_or_none(project_id=state.project_id, metric=MONTHLY[limit], period=period())
    return row.value if row else 0


async def consume(state: Any, limit: str) -> None:
    """Count one against a monthly *limit*; refuse once the allowance is used up."""
    metric = MONTHLY[limit]
    allowed = state.limit(limit)
    if allowed and await used(state, limit) >= allowed:
        raise QuotaExceeded(limit, allowed, await used(state, limit))
    updated = await UsageCounter.filter(project_id=state.project_id, metric=metric, period=period()).update(value=F("value") + 1)
    if not updated:
        await UsageCounter.get_or_create(project_id=state.project_id, metric=metric, period=period(), defaults={"value": 0})
        await UsageCounter.filter(project_id=state.project_id, metric=metric, period=period()).update(value=F("value") + 1)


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
        count = await JobRun.filter(env=state.env_name, status__in=["queued", "retrying"]).count()
    else:
        count = await model.filter(env=state.env_name, **lookup).count()
    if count >= allowed:
        raise QuotaExceeded(limit, allowed, count)
