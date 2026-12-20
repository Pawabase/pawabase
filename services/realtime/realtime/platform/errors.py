"""Failures realtime reports on purpose, beyond gatekit's envelope."""

from __future__ import annotations

import logging
from typing import Any

from gatekit import PawabaseError

logger = logging.getLogger("realtime.limits")

NOUNS = {
    "max_realtime_channels": "realtime channels in use",
    "max_realtime_messages_per_month": "realtime messages this month",
}


class ServiceUnavailable(PawabaseError):
    """Another service of the instance could not answer, and nothing usable is cached."""

    status = 503
    code = "unavailable"


class QuotaExceeded(PawabaseError):
    """The project's plan does not allow this."""

    status = 403
    code = "quota_exceeded"

    def __init__(self, limit: str, allowed: int, used: int) -> None:
        super().__init__(
            f"This project's plan allows {allowed:,} {NOUNS.get(limit, limit)}; it has {used:,}.",
            hint="Remove some, or move the project to a larger plan.",
            details={"limit": limit, "allowed": allowed, "used": used},
        )


def allowance(limits: dict[str, Any] | None, name: str) -> int:
    """The limit *name* in *limits*, or 0 (unlimited). Malformed values count as unlimited and are logged, never raised."""
    value = (limits or {}).get(name) or 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        logger.error("ignoring invalid project limit %s=%r", name, value)
        return 0
    return value
