"""What routes ask of the gate: the environment's auth settings, and the signed-in person."""

from __future__ import annotations

from sillo import HttpContext
from sillo.exceptions import HTTPException

from kessi.container import kessi_of
from kessi.control.environments.config import AuthConfig
from kessi.control.gate.context import require_context, require_service
from kessi.control.gate.middleware import principal_of
from kessi.control.gate.principal import Principal
from kessi.identity.accounts.models import User
from kessi.identity.accounts.service import get_user


async def config_for(ctx: HttpContext) -> AuthConfig:
    return await kessi_of(ctx).config(require_context(ctx).env)


async def signed_in_user(ctx: HttpContext) -> tuple[User, Principal]:
    """The signed-in person (not a machine), or 401/403."""
    context = require_context(ctx)
    principal = principal_of(ctx)
    if principal is None or principal.kind != "user":
        raise HTTPException(status_code=401, detail="sign in first")
    if principal.is_machine:
        raise HTTPException(status_code=403, detail="this route is for people, not machines")
    user = await get_user(context.env, principal.identity)
    if user is None or user.is_disabled:
        raise HTTPException(status_code=401, detail="the account is not available")
    return user, principal


async def reach(ctx: HttpContext, env: str) -> AuthConfig:
    """A management route on environment *env*: a secret key (or the admin token) that reaches it. Returns its auth settings."""
    context = require_service(ctx)
    if context.key_id != "admin" and not context.reaches(env):
        raise HTTPException(status_code=403, detail="this key does not reach that environment")
    return await kessi_of(ctx).config(env)
