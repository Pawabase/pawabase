"""When a schedule runs."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from croniter import croniter


def next_time(trigger: dict[str, Any], after: float) -> float:
    if trigger.get("every"):
        return after + trigger["every"]
    return croniter(trigger["cron"], datetime.fromtimestamp(after, ZoneInfo(trigger["timezone"]))).get_next(float)


def upcoming(trigger: dict[str, Any], count: int = 5) -> list[float]:
    """The next times of a schedule that is on."""
    if not trigger["enabled"] or not trigger["next_at"]:
        return []
    times = [trigger["next_at"]]
    while len(times) < count:
        times.append(next_time(trigger, times[-1]))
    return times


def is_cron(text: str) -> bool:
    return len(text.split()) == 5 and croniter.is_valid(text)


def is_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return False
    return True
