"""Guest accounts: sign in with no details, keep working, and become a real account later.

A guest is an ordinary :class:`~kessi.identity.accounts.models.User` whose address is a reserved, undeliverable one, so every rule that
needs an email still holds. Upgrading swaps in a real address (and optionally a password).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tortoise.expressions import Q

from kessi.identity.accounts.models import User
from kessi.identity.accounts.service import GUEST_DOMAIN


async def purge(retention_days: int, *, now: datetime | None = None) -> int:
    """Remove guests nobody has used for *retention_days* (``0`` keeps them). Returns how many went."""
    if retention_days <= 0:
        return 0
    cutoff = (now or datetime.now(UTC)) - timedelta(days=retention_days)
    idle = Q(last_login__lt=cutoff) | Q(last_login=None, created_at__lt=cutoff)
    ids = await User.filter(idle, email__endswith=f"@{GUEST_DOMAIN}").values_list(
        "id", flat=True
    )
    if ids:
        await User.filter(id__in=list(ids)).delete()
    return len(ids)
