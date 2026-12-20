"""What routes ask of the gate: the instance's auth settings, and the signed-in person."""

from __future__ import annotations

from sillo import HttpContext
from sillo.exceptions import HTTPException

from kessi.container import kessi_of
from kessi.control.gate.context import require_context, require_service
from kessi.control.gate.middleware import principal_of
from kessi.control.gate.principal import Principal
from kessi.control.settings.config import AuthConfig
from kessi.identity.accounts.models import User
from kessi.identity.accounts.service import get_user


async def config_for(ctx: HttpContext) -> AuthConfig:
    require_context(ctx)
    return await kessi_of(ctx).config()


async def signed_in_user(ctx: HttpContext) -> tuple[User, Principal]:
    """The signed-in person (not a machine), or 401/403."""
    require_context(ctx)
    principal = principal_of(ctx)
    if principal is None or principal.kind != "user":
        raise HTTPException(status_code=401, detail="sign in first")
    if principal.is_machine:
        raise HTTPException(status_code=403, detail="this route is for people, not machines")
    user = await get_user(principal.identity)
    if user is None or user.is_disabled:
        raise HTTPException(status_code=401, detail="the account is not available")
    return user, principal


async def reach(ctx: HttpContext) -> AuthConfig:
    """A management route: a secret key (or the admin token). Returns the instance's auth settings."""
    require_service(ctx)
    return await kessi_of(ctx).config()
