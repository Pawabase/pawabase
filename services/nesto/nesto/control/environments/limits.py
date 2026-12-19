"""What this instance may hold: its own settings, an environment's ``<ENV>_*`` variables, and the project's plan. 0 means no limit."""

from __future__ import annotations

from typing import Any

from gatekit import PawabaseError
from sillo.exceptions import HTTPException

from nesto.container import Nesto
from nesto.control.access import settings_of
from nesto.control.environments import envvars


def limit(env: str, key: str, default: int) -> int:
    """A limit for *env*: its own variable (``PRODUCTION_MAX_USERS``) before the instance's."""
    return envvars.integer(env, key, default)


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


async def require_environment_capacity(n: Nesto, env: str, extra: int, *, used: int) -> None:
    maximum = n.settings.max_environments
    if maximum and used + extra > maximum:
        raise HTTPException(status_code=403, detail="the installation environment limit has been reached")
    allowed = planned(await settings_of(n, env), "max_environments")
    if allowed and used + extra > allowed:
        raise QuotaExceeded("max_environments", allowed, used, "environment", "environments")
