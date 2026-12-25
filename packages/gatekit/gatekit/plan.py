"""What the project's plan (``project_limits`` in idhub's settings) lets it do. Only the platform writes it; without one nothing is limited."""

from __future__ import annotations

from typing import Any

from gatekit.errors import PawabaseError

WORDS = {"sso": "Company sign-in (SSO)", "domains": "Your own domain", "audit": "The audit log"}


class PlanNeeded(PawabaseError):
    status = 403
    code = "plan_needed"


def leaves_out(limits: dict[str, Any] | None, part: str) -> bool:
    return part in ((limits or {}).get("without") or [])


def require(limits: dict[str, Any] | None, part: str) -> None:
    """Refuse *part* when the plan leaves it out."""
    if leaves_out(limits, part):
        raise PlanNeeded(f"{WORDS.get(part, part)} is not in the {(limits or {}).get('plan')} plan.", hint="Move the project to a larger plan.", details={"needs": part})


def reach(limits: dict[str, Any] | None, minutes: int) -> int:
    """*minutes*, once the plan lets analytics look that far back."""
    days = (limits or {}).get("analytics_days") or 0
    if days and minutes > days * 1440:
        raise PlanNeeded(f"This plan shows the last {days} day{'s' if days != 1 else ''} of analytics.", hint="Move the project to a larger plan.", details={"needs": "analytics_days"})
    return minutes


def shows_brand(limits: dict[str, Any] | None) -> bool:
    """Whether pages and mails say "Powered by Pawabase": unless the plan includes leaving it out."""
    return not limits or leaves_out(limits, "unbranded")
