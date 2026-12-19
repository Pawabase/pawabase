"""Plan limits on data. Zero or absent means unlimited; a refusal is ``403 quota_exceeded`` with the limit and usage in ``details``."""

from __future__ import annotations

import logging
import time
from typing import Any

from gatekit import PawabaseError

logger = logging.getLogger("tablo.quotas")

_sizes: dict[str, tuple[float, int | None]] = {}
SIZE_SECONDS = 60.0


class QuotaExceeded(PawabaseError):
    """The project's plan does not allow this."""

    status = 403
    code = "quota_exceeded"

    def __init__(self, limit: str, allowed: int, used: int) -> None:
        super().__init__(
            f"This project's plan allows {allowed:,} bytes of database; it has {used:,}.",
            hint="Remove some, or move the project to a larger plan.",
            details={"limit": limit, "allowed": allowed, "used": used},
        )


def allowance(limits: dict[str, Any] | None, name: str) -> int:
    """The limit *name*, or 0 (unlimited). Malformed values count as unlimited and are logged, never raised."""
    value = (limits or {}).get(name) or 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        logger.error("ignoring invalid project limit %s=%r", name, value)
        return 0
    return value


async def check_database(state: Any) -> None:
    """Refuse a write that adds data while the environment's data is over ``max_database_bytes``. Deleting stays possible."""
    allowed = allowance(state.environment.limits, "max_database_bytes")
    if not allowed:
        return
    now = time.monotonic()
    cached = _sizes.get(state.env_name)
    if cached is None or cached[0] < now:
        size = await (await state.source()).size_bytes()
        cached = _sizes[state.env_name] = (now + SIZE_SECONDS, size)
    size = cached[1]
    if size is not None and size >= allowed:
        raise QuotaExceeded("max_database_bytes", allowed, size)


def forget_database_size(env: str) -> None:
    _sizes.pop(env, None)
