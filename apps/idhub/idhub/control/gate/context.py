"""The credential a request carries."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from sillo.exceptions import HTTPException

from idhub.platform.errors import PawabaseError

SCOPE_KEY = "pawabase.context"
PRINCIPAL_KEY = "pawabase.principal"


@dataclass(frozen=True, slots=True)
class PlatformContext:
    """The resolved credential of a request.

    Attributes:
        role: ``anon`` (publishable key) or ``service`` (secret key, the admin token, or Studio): service bypasses policies.
        key_id: The API key presented, if any.
        scopes: The key's scopes; empty is unrestricted within the role.
        platform: The instance's admin token was presented. Only whoever runs the server has it; a project's owner does not.
    """

    role: str = "anon"
    key_id: str | None = None
    scopes: tuple[str, ...] = field(default_factory=tuple)
    platform: bool = False

    @property
    def is_service(self) -> bool:
        return self.role == "service"

    def allows_scope(self, scope: str) -> bool:
        if not self.scopes:
            return True
        family = scope.split(":", 1)[0]
        return scope in self.scopes or f"{family}:*" in self.scopes or "*" in self.scopes


def current_context(ctx: Any) -> PlatformContext | None:
    return ctx.scope.get(SCOPE_KEY)


def require_context(ctx: Any) -> PlatformContext:
    found = current_context(ctx)
    if found is None:
        raise PawabaseError("Send a valid API key in the apikey header.", status=401, code="missing_api_key")
    return found


def require_service(ctx: Any) -> PlatformContext:
    """A secret key (or the admin token): the management routes."""
    context = require_context(ctx)
    if not context.is_service:
        raise HTTPException(status_code=401, detail="a secret key is required")
    return context


def require_platform(ctx: Any) -> PlatformContext:
    """The admin token: what the platform sets on a project and its owner may not change."""
    context = require_context(ctx)
    if not context.platform:
        raise PawabaseError("Only the platform can change this.", status=403, code="platform_only")
    return context
