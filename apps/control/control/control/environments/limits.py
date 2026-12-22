"""What this instance may hold: its own settings, an environment's ``<ENV>_*`` variables, and the project's plan. 0 means no limit."""

from __future__ import annotations

from typing import Any

from gatekit import PawabaseError

from control.delivery import envvars


def limit(key: str, default: int) -> int:
    """A limit: its variable (``PAWABASE_MAX_USERS``) before the default."""
    return envvars.integer(key, default)


def planned(settings: dict[str, Any] | None, name: str) -> int:
    """The plan's limit *name*. Absent or malformed is no limit."""
    value = ((settings or {}).get("project_limits") or {}).get(name)
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


class QuotaExceeded(PawabaseError):
    status = 403
    code = "quota_exceeded"

    def __init__(self, name: str, allowed: int, used: int, one: str, many: str) -> None:
        super().__init__(
            f"This project's plan allows {allowed:,} {one if allowed == 1 else many}; it has {used:,}.",
            hint="Remove some, or move the project to a larger plan.",
            details={"limit": name, "allowed": allowed, "used": used},
        )
