"""Refusals with a status and a stable code, and the plan limits."""

from __future__ import annotations

import logging
from typing import Any

from gatekit import PawabaseError

logger = logging.getLogger("tendo")


class AgentError(Exception):
    """What went wrong, with the HTTP status to answer with and a stable ``code`` for a caller to branch on."""

    def __init__(self, message: str, *, status: int = 400, code: str = "invalid", details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code
        self.details = details

    def body(self) -> dict[str, Any]:
        out: dict[str, Any] = {"error": self.code, "message": self.message}
        if self.details is not None:
            out["details"] = self.details
        return out


class QuotaExceeded(PawabaseError):
    """The project's plan does not allow this."""

    status = 403
    code = "quota_exceeded"

    def __init__(self, limit: str, allowed: int, used: int) -> None:
        noun = {"max_backups": "backup"}.get(limit, limit)
        super().__init__(
            f"This project's plan allows {allowed:,} {noun}{'' if allowed == 1 else 's'}; it has {used:,}.",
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
