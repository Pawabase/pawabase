"""The plan's monthly email limits. One instance is one project, so the month's count covers every environment."""

from __future__ import annotations

from datetime import UTC, datetime

from gatekit import PawabaseError
from tortoise import connections

from control.delivery.mail.models import MailUsage
from control.delivery.state import State
from control.platform.ids import new_ulid

METERED = {"max_emails_per_month": "emails", "max_pawabase_emails_per_month": "pawabase_emails"}
NOUNS = {"max_emails_per_month": "emails this month", "max_pawabase_emails_per_month": "emails this month through Pawabase mail"}

#: One statement, so two senders at the last unit cannot both have it. No row comes back when the limit is reached.
COUNT = """
INSERT INTO pb_mail_usage (id, metric, period, value, created_at, updated_at) VALUES ($1, $2, $3, 1, $5, $5)
ON CONFLICT (metric, period) DO UPDATE SET value = pb_mail_usage.value + 1, updated_at = $5
WHERE $4::bigint = 0 OR pb_mail_usage.value < $4::bigint
RETURNING value
"""


class QuotaExceeded(PawabaseError):
    """The project's plan does not allow this."""

    status = 403
    code = "quota_exceeded"

    def __init__(self, limit: str, allowed: int, used: int) -> None:
        super().__init__(
            f"This project's plan allows {allowed:,} {NOUNS[limit]}; it has {used:,}.",
            hint="Remove some, or move the project to a larger plan.",
            details={"limit": limit, "allowed": allowed, "used": used},
        )


def period() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


async def used(metric: str) -> int:
    """This month's count of ``emails`` or ``pawabase_emails``."""
    row = await MailUsage.get_or_none(metric=metric, period=period())
    return row.value if row else 0


def allowance(state: State, limit: str) -> int:
    """The plan's limit, or 0 for none. A malformed value counts as none."""
    value = state.project_limits.get(limit) or 0
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


async def consume(state: State, limit: str) -> None:
    """Count one use, or raise :class:`QuotaExceeded` when the month's are used up."""
    allowed, metric = allowance(state, limit), METERED[limit]
    if not await connections.get("default").execute_query_dict(COUNT, [new_ulid(), metric, period(), allowed, datetime.now(UTC)]):
        raise QuotaExceeded(limit, allowed, await used(metric))
