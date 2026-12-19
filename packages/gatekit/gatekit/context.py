"""Which environment a request belongs to, with what credential, and who is calling. Set by :class:`gatekit.middleware.GateMiddleware`."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sillo.exceptions import HTTPException

from gatekit.errors import PawabaseError
from gatekit.principal import Principal, policy_auth

SCOPE_KEY = "pawabase.context"
PRINCIPAL_KEY = "pawabase.principal"
IP_KEY = "pawabase.client_ip"


@dataclass(frozen=True, slots=True)
class PlatformContext:
    """The resolved API key: its environment, its role (``anon`` or ``service``; service bypasses policies), scopes and reach."""

    env: str
    role: str = "anon"
    key_id: str | None = None
    scopes: tuple[str, ...] = field(default_factory=tuple)
    environments: tuple[str, ...] = field(default_factory=tuple)

    def reaches(self, env: str) -> bool:
        return env == self.env or env in self.environments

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


def principal_of(ctx: Any) -> Principal | None:
    """The signed-in person or machine, if the request carries a token."""
    return ctx.scope.get(PRINCIPAL_KEY)


def client_ip(ctx: Any) -> str | None:
    return ctx.scope.get(IP_KEY)


def require_context(ctx: Any) -> PlatformContext:
    found = current_context(ctx)
    if found is None:
        raise PawabaseError("Send a valid API key in the apikey header.", status=401, code="missing_api_key")
    return found


def require_principal(ctx: Any) -> Principal:
    require_context(ctx)
    found = principal_of(ctx)
    if found is None:
        raise HTTPException(status_code=401, detail="sign in first")
    return found


def require_service(ctx: Any) -> PlatformContext:
    context = require_context(ctx)
    if not context.is_service:
        raise HTTPException(status_code=401, detail="a secret key is required")
    return context


def manage(ctx: Any, env: str) -> PlatformContext:
    """The first line of every ``/platform/v1/envs/{env}/…`` handler: a secret key that reaches *env*."""
    context = require_service(ctx)
    if not context.reaches(env):
        raise HTTPException(status_code=403, detail="This API key does not reach this environment")
    return context


def actor(ctx: Any) -> str | None:
    """Who is acting, for audit trails: the person's email or id, else the key."""
    person = principal_of(ctx)
    if person is not None:
        return person.email or person.identity
    context = current_context(ctx)
    return f"key:{context.key_id}" if context is not None and context.key_id else None


def credential_context(ctx: Any) -> dict[str, Any]:
    """What policies see under ``credential``."""
    context = current_context(ctx)
    if context is None:
        return {"role": "none", "is_service": False, "scopes": [], "key_id": None}
    return {"role": context.role, "is_service": context.is_service, "scopes": list(context.scopes), "key_id": context.key_id}


def _plain(mapping: Any) -> dict[str, Any]:
    if mapping is None:
        return {}
    inner = getattr(mapping, "data", None)
    return dict(inner) if isinstance(inner, dict) else dict(mapping)


def policy_context(ctx: Any, *, record: Mapping[str, Any] | None = None, input: Any = None, extra: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The evaluation context for ``vetto.engine.PolicyEngine.check`` and ``.plan``: the old server's, key for key."""
    context = current_context(ctx)
    out: dict[str, Any] = {
        "auth": policy_auth(principal_of(ctx)),
        "credential": credential_context(ctx),
        "request": {
            "method": ctx.scope.get("method"),
            "path": ctx.scope.get("path"),
            "ip": client_ip(ctx),
            "params": _plain(getattr(ctx, "path_params", None)),
            "query": dict(ctx.query_params) if hasattr(ctx, "query_params") else {},
        },
        "env": context.env if context else None,
        "record": dict(record) if record is not None else None,
        "input": input,
    }
    if extra:
        out.update(extra)
    return out
