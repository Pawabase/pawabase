"""The builder's plan limits: messages a month, and extra ones paid from the organization's balance.

Plan limits read ``project_limits`` from the environment's settings in the registry when present; absent means no limit.
Zero for ``builder_messages_per_month`` means the plan doesn't include the builder.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

from gatekit.errors import PawabaseError
from tortoise.exceptions import IntegrityError
from tortoise.expressions import F

from mindr.platform.models import UsageCounter

logger = logging.getLogger("mindr.quotas")

BUILDER = "builder_messages_per_month"
BUILDER_METRIC = "builder_messages"
EXTRA = "builder_extra_per_month"
EXTRA_METRIC = "builder_extra"


class QuotaExceeded(PawabaseError):
    status = 403
    code = "quota_exceeded"

    def __init__(self, limit: str, allowed: int, used: int) -> None:
        super().__init__(
            f"This project's plan allows {allowed:,} builder messages; it has used {used:,}.",
            hint="Wait until next month, or move the project to a larger plan.",
            details={"limit": limit, "allowed": allowed, "used": used},
        )


class BuilderNotIncluded(PawabaseError):
    status = 403
    code = "builder_not_included"

    def __init__(self) -> None:
        super().__init__(
            "The AI builder isn't included in this project's plan.",
            hint="Move the project to a paid plan to use it.",
            details={"limit": BUILDER, "allowed": 0, "used": 0},
        )


def month() -> tuple[str, datetime]:
    now = datetime.now(UTC)
    return now.strftime("%Y-%m"), now


def allowance(limits: dict[str, Any] | None, name: str) -> int:
    value = (limits or {}).get(name) or 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        logger.error("ignoring invalid project limit %s=%r", name, value)
        return 0
    return value


def builder_allowance(limits: dict[str, Any] | None) -> int | None:
    """Messages a month the plan allows: None for no limit (no limits at all), 0 when the plan doesn't include the builder."""
    if not limits:
        return None
    if BUILDER not in limits:
        return 0
    value = limits[BUILDER]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        logger.error("ignoring invalid project limit %s=%r", BUILDER, value)
        return None
    return value


async def _count(env: str, metric: str) -> int:
    row = await UsageCounter.get_or_none(env=env, metric=metric, period=month()[0])
    return row.value if row else 0


async def builder_usage(state: Any) -> dict[str, Any]:
    limits = await state.project_limits()
    allowed = builder_allowance(limits)
    used = extra_used = 0
    if allowed is not None:
        used = await _count(state.env_name, BUILDER_METRIC)
        extra_used = await _count(state.env_name, EXTRA_METRIC)
    extra = allowance(limits, EXTRA) if allowed is not None else 0
    left = None if allowed is None else max(0, allowed - used)
    return {
        "included": allowed != 0,
        "allowed": allowed,
        "used": used,
        "left": left,
        "extra": {"on": bool(extra), "allowed": extra, "used": extra_used, "left": max(0, extra - extra_used)},
    }


async def _take(env: str, metric: str, allowed: int) -> bool:
    period = month()[0]
    try:
        row, _ = await UsageCounter.get_or_create(env=env, metric=metric, period=period, defaults={"value": 0})
    except IntegrityError:
        row = await UsageCounter.get(env=env, metric=metric, period=period)
    return bool(await UsageCounter.filter(id=row.id, value__lt=allowed).update(value=F("value") + 1))


async def use_builder_message(state: Any) -> str | None:
    allowed = builder_allowance(await state.project_limits())
    if allowed is None:
        return None
    if allowed == 0:
        raise BuilderNotIncluded()
    if await _take(state.env_name, BUILDER_METRIC, allowed):
        return "plan"
    extra = allowance(await state.project_limits(), EXTRA)
    if extra and await _take(state.env_name, EXTRA_METRIC, extra):
        return "extra"
    raise QuotaExceeded(BUILDER, allowed, allowed)


async def return_builder_message(state: Any, taken: str | None) -> None:
    if not taken:
        return
    await UsageCounter.filter(
        env=state.env_name, metric=EXTRA_METRIC if taken == "extra" else BUILDER_METRIC, period=month()[0], value__gt=0
    ).update(value=F("value") - 1)
