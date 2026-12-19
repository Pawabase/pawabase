"""Resolving every request's credentials before a route runs.

* ``apikey`` (header or query): a project key, resolved to a :class:`PlatformContext` for the environment the request names
  (``x-environment``; none means the default).
* ``x-kessi-admin``: the instance's admin token, used by the platform before any key exists. It acts as a secret key.
* ``Authorization: Bearer``: a person's access token, a person's own key (``pbu_…``) or a machine's key (``pbm_…``); keys are turned
  into short-lived access tokens here, so every route that accepts a signed-in person accepts them.

Nothing is refused here except a credential that is present and wrong: routes decide whether they need one.
"""

from __future__ import annotations

import hmac
from collections.abc import Awaitable, Callable
from typing import Any

from sillo import HttpContext, json

from kessi.container import kessi_of
from kessi.control.environments.models import Environment
from kessi.control.gate.context import PRINCIPAL_KEY, SCOPE_KEY, PlatformContext
from kessi.control.gate.principal import Principal
from kessi.credentials.api_keys import service as api_keys
from kessi.credentials.machines import service as machines
from kessi.credentials.user_keys import service as user_keys
from kessi.platform.clientinfo import client_ip
from kessi.security.signing.service import TokenInvalid, verify_access_token

ENV_HEADERS = ("x-environment", "x-pawabase-env")


KEY_MESSAGE = "Send a valid API key in the apikey header."


def _refuse(status: int, error: str, message: str) -> Any:
    """The old edge's refusal body: a stable ``error`` code and a ``message``."""
    return json({"error": error, "message": message}, status_code=status)


def _wanted_env(ctx: HttpContext) -> str | None:
    for header in ENV_HEADERS:
        if value := ctx.headers.get(header):
            return value.strip()
    return None


async def _admin_context(ctx: HttpContext) -> PlatformContext | None:
    k = kessi_of(ctx)
    supplied = ctx.headers.get("x-kessi-admin") or ""
    if not (k.settings.admin_token and supplied and hmac.compare_digest(supplied, k.settings.admin_token)):
        return None
    names = [e.name for e in await Environment.all()]
    wanted = _wanted_env(ctx)
    default = await Environment.filter(is_default=True).first()
    env = wanted if wanted in names else (default.name if default else (wanted or ""))
    return PlatformContext(env=env, role="service", key_id="admin", environments=tuple(names))


async def gate(ctx: HttpContext, call_next: Callable[[], Awaitable[Any]]) -> Any:
    k = kessi_of(ctx)
    context = await _admin_context(ctx)
    raw = ctx.headers.get("apikey") or ctx.query_params.get("apikey")
    if context is None and raw:
        try:
            info = await api_keys.resolve(k, raw, _wanted_env(ctx))
        except api_keys.KeyRejected as exc:
            reason = str(exc)
            return _refuse(401, "invalid_api_key", KEY_MESSAGE if reason == "invalid API key" else reason)
        context = PlatformContext(
            env=info["env"], role=info["role"], key_id=info["key_id"], scopes=tuple(info["scopes"]), environments=tuple(info["environments"])
        )
    if context is not None:
        ctx.scope[SCOPE_KEY] = context
    bearer = ctx.headers.get("authorization") or ""
    if context is not None and bearer.lower().startswith("bearer "):
        token = bearer[7:].strip()
        try:
            if user_keys.looks_like_key(token):
                token = await user_keys.mint(k, token, env=context.env, config=await k.config(context.env), ip=client_ip(ctx))
            elif machines.looks_like_key(token):
                token = await machines.mint(k, token, env=context.env, config=await k.config(context.env), ip=client_ip(ctx))
            claims = await verify_access_token(k.signer, token, env=context.env)
        except (user_keys.KeyRefused, machines.MachineRefused) as exc:
            return _refuse(401, "invalid_credentials", str(exc))
        except TokenInvalid as exc:
            if str(exc) == "expired":
                return _refuse(401, "token_expired", "The access token has expired; refresh it.")
            return _refuse(401, "invalid_token", "The access token isn't valid.")
        ctx.scope[PRINCIPAL_KEY] = Principal("user", claims)
    return await call_next()


def principal_of(ctx: HttpContext) -> Principal | None:
    return ctx.scope.get(PRINCIPAL_KEY)
