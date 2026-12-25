"""The plan allowances identity enforces: active users, monthly active users, second factors per user, sessions per user."""

from __future__ import annotations

from datetime import UTC, datetime

from idhub.control.settings.config import AuthConfig
from idhub.identity.accounts.models import User
from idhub.identity.sessions.models import SessionInfo
from idhub.platform.errors import require_room
from idhub.security.mfa.models import MfaFactor


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def check_users(config: AuthConfig) -> None:
    """Room for one more active user across the whole project (every environment counts)."""
    allowed = config.allowance("max_active_users")
    if allowed:
        require_room("max_active_users", allowed, await User.filter(deleted_at=None).count())


async def monthly_users() -> int:
    """How many different people have a session made this month."""
    active = await SessionInfo.filter(created_at__gte=month_start()).distinct().values_list("user_id", flat=True)
    return len(set(active))


async def check_monthly_user(config: AuthConfig, user: User) -> None:
    """A user not yet active this month counts against ``max_users_per_month``; one already counted is free."""
    allowed = config.allowance("max_users_per_month")
    if not allowed:
        return
    start = month_start()
    if await SessionInfo.filter(user_id=user.id, created_at__gte=start).exists():
        return
    require_room("max_users_per_month", allowed, await monthly_users())


async def check_mfa_factors(config: AuthConfig, user: User) -> None:
    allowed = config.allowance("max_mfa_factors_per_user")
    if allowed:
        require_room("max_mfa_factors_per_user", allowed, await MfaFactor.filter(user_id=user.id).count())
