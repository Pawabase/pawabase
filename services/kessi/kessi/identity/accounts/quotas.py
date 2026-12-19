"""The plan allowances identity enforces: active users, monthly active users, second factors per user, sessions per user."""

from __future__ import annotations

from datetime import UTC, datetime

from kessi.control.environments.config import AuthConfig
from kessi.identity.accounts.models import User
from kessi.identity.sessions.models import SessionInfo
from kessi.platform.errors import require_room
from kessi.security.mfa.models import MfaFactor


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def check_users(config: AuthConfig) -> None:
    """Room for one more active user across the whole project (every environment counts)."""
    allowed = config.allowance("max_active_users")
    if allowed:
        require_room("max_active_users", allowed, await User.filter(deleted_at=None).count())


async def check_monthly_user(config: AuthConfig, user: User) -> None:
    """A user not yet active this month counts against ``max_users_per_month``; one already counted is free."""
    allowed = config.allowance("max_users_per_month")
    if not allowed:
        return
    start = month_start()
    if await SessionInfo.filter(user_id=user.id, created_at__gte=start).exists():
        return
    active = await SessionInfo.filter(created_at__gte=start).distinct().values_list("user_id", flat=True)
    require_room("max_users_per_month", allowed, len(set(active)))


async def check_mfa_factors(config: AuthConfig, user: User) -> None:
    allowed = config.allowance("max_mfa_factors_per_user")
    if allowed:
        require_room("max_mfa_factors_per_user", allowed, await MfaFactor.filter(user_id=user.id).count())
