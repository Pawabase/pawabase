"""Sillo authentication backends and middleware shared by every service.

Each backend is an ordinary Sillo :class:`~sillo.auth.backend.AuthenticationBackend`,
so services declare them with ``SilloApp(auth=[...])`` and gate routes with
``useAuth`` (or the policy gate built on it). Sillo also documents each backend in
the OpenAPI document from the same declaration.
"""

from __future__ import annotations

from typing import Any

from sillo.auth.backend import AuthenticationBackend
from sillo.auth.model import AuthResult

from pawabase_server.core.context import CONTEXT_HEADER, SCOPE_KEY, bind_context, reset_context
from pawabase_server.core.principal import encode_identity
from pawabase_server.core.tokens import (
    TokenInvalid,
    verify_context_token,
    verify_service_token,
    verify_user_token,
)
from pawabase_server.db import tenancy

SERVICE_HEADER = "x-pawabase-service"

_FAIL = AuthResult(success=False, identity="", scope="")


def _bearer(headers: Any) -> str | None:
    value = headers.get("authorization") or ""
    if value[:7].lower() == "bearer ":
        return value[7:].strip() or None
    return None


def _apikey(headers: Any) -> str | None:
    """Extract apikey from the apikey header."""
    value = headers.get("apikey") or ""
    return value.strip() or None


class ContextMiddleware:
    """Verify the gateway's ``X-Pawabase-Context`` header and expose it.

    Register it with ``app.use`` *after* constructing ``SilloApp(auth=[...])``:
    Sillo builds middleware inside-out, so this runs first and the user backend
    already knows which environment a bearer token must belong to.

    A header that fails verification is dropped rather than rejected here, so
    public routes keep working. Routes that need an environment use
    :func:`~pawabase_server.core.context.require_context`.
    """

    def __init__(self, secret: str) -> None:
        self.secret = secret
        self.app: Any = None

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        context = None
        for name, value in scope.get("headers", ()):
            if name == CONTEXT_HEADER.encode():
                try:
                    context = verify_context_token(value.decode("latin-1"), self.secret)
                except TokenInvalid:
                    context = None
                break
        scope[SCOPE_KEY] = context
        token = bind_context(context)
        try:
            # The request reads and writes the platform database of its environment's project (db.tenancy): the context names the
            # environment; without one, the path or the x-environment header may.
            name = context.env if context is not None else tenancy.env_of_scope(scope)
            if name and tenancy.current_project() is None:
                async with tenancy.use_env(name):
                    await self.app(scope, receive, send)
            else:
                await self.app(scope, receive, send)
        finally:
            reset_context(token)


class UserBackend(AuthenticationBackend):
    """An application user's bearer access token, issued by Accounts.

    The environment comes from the request's platform context, so a token
    issued for another environment fails even if the signature would be valid
    there.
    """

    name = "bearerAuth"

    def __init__(self, master_secret: str, description: str | None = None) -> None:
        self.master_secret = master_secret
        self.description = description or "A user access token issued by Accounts."

    def describe(self):
        from sillo.openapi.models import HTTPBearer

        return HTTPBearer(
            type="http", scheme="bearer", bearerFormat="JWT", description=self.description
        )

    async def authenticate(self, ctx) -> AuthResult:
        token = _bearer(ctx.headers)
        context = ctx.scope.get(SCOPE_KEY)
        if not token or context is None:
            return _FAIL
        try:
            claims = verify_user_token(token, self.master_secret, env=context.env)
        except TokenInvalid:
            return _FAIL
        return AuthResult(success=True, identity=encode_identity("user", claims), scope="user")


class ServiceBackend(AuthenticationBackend):
    """Another Pawabase service, such as Studio, acting for the runtime.

    The token is addressed to this service by name, so a token minted for
    a token minted for one audience cannot be replayed against another.
    """

    name = "serviceToken"

    def __init__(self, secret: str, audience: str, description: str | None = None) -> None:
        self.secret = secret
        self.audience = audience
        self.description = description or "A short-lived token minted by another Pawabase service."

    def describe(self):
        from sillo.openapi.models import APIKey

        return APIKey.model_validate(
            {
                "type": "apiKey",
                "name": SERVICE_HEADER,
                "in": "header",
                "description": self.description,
            }
        )

    async def authenticate(self, ctx) -> AuthResult:
        token = ctx.headers.get(SERVICE_HEADER)
        if not token:
            return _FAIL
        try:
            claims = verify_service_token(token, self.secret, audience=self.audience)
        except TokenInvalid:
            return _FAIL
        claims.setdefault("roles", ["admin"])
        return AuthResult(
            success=True, identity=encode_identity("service", claims), scope="service"
        )
