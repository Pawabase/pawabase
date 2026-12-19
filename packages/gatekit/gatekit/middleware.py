"""Credentials and key rules, checked before a route runs, for HTTP and WebSockets alike.

``app.use(GateMiddleware, kit=kit)``. A credential that is present and wrong is refused here; a missing one is left to the route, which
calls ``require_context``, ``require_principal``, ``require_service`` or ``manage``. Registered before ``Record`` is installed, so the
database context wraps it.
"""

from __future__ import annotations

import logging
from typing import Any

from gatekit import rules
from gatekit.clientip import TrustedProxies, parse_address
from gatekit.context import IP_KEY, PRINCIPAL_KEY, SCOPE_KEY, PlatformContext
from gatekit.kit import KeyRejected, Kit, TokenRejected, Unavailable
from gatekit.refusals import WS_UNAUTHORIZED, Refusal, close_websocket, respond
from gatekit.request import Request, plausible_key

logger = logging.getLogger("gatekit")

KEY_MESSAGE = "Send a valid API key in the apikey header."
UNAVAILABLE = Refusal(503, "key_service_unavailable", "Try again shortly.", ws_code=1011)


class GateMiddleware:
    def __init__(self, app: Any, *, kit: Kit) -> None:
        self.app = app
        self.kit = kit
        self.trusted = TrustedProxies(kit.settings.trusted_proxies)

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        peer = scope.get("client")
        via_proxy = self.trusted.trusts(parse_address(peer[0] if peer else None))
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        request = Request.of(scope, self.trusted.client_ip(scope, headers), via_proxy=via_proxy)
        refusal = await self._admit(scope, request)
        if refusal is None:
            await self.app(scope, receive, send)
        elif scope["type"] == "websocket":
            await receive()
            await close_websocket(send, refusal)
        else:
            await respond(send, refusal, request.headers.get("x-request-id"))

    async def _admit(self, scope: dict[str, Any], request: Request) -> Refusal | None:
        scope[IP_KEY] = request.client_ip
        raw = request.api_key()
        if raw is None:
            return None
        if not plausible_key(raw):
            return Refusal(401, "invalid_api_key", KEY_MESSAGE, ws_code=WS_UNAUTHORIZED)
        env = request.environment_hint() or request.headers.get("x-pawabase-env")
        try:
            info = await self.kit.resolve(raw, env)
        except KeyRejected as exc:
            reason = str(exc)
            return Refusal(401, "invalid_api_key", KEY_MESSAGE if reason in ("", "invalid API key") else reason, ws_code=WS_UNAUTHORIZED)
        except Unavailable:
            logger.warning("key lookup failed", exc_info=True)
            return UNAVAILABLE
        context = PlatformContext(
            env=info["env"], role=info["role"], key_id=info["key_id"], scopes=tuple(info["scopes"]), environments=tuple(info["environments"])
        )
        if (refusal := rules.evaluate(request, context, info, served=None)) is not None:
            return refusal
        scope[SCOPE_KEY] = context
        bearer = request.headers.get("authorization", "")
        token = bearer[7:].strip() if bearer[:7].lower() == "bearer " else ""
        if not token and scope["type"] == "websocket":
            token = dict(request.query).get("access_token", "")
        if token and token != raw:
            try:
                principal = await self.kit.principal(token, context.env, request.client_ip)
            except TokenRejected as exc:
                return Refusal(401, exc.code, str(exc), ws_code=WS_UNAUTHORIZED)
            except Unavailable:
                logger.warning("token check failed", exc_info=True)
                return UNAVAILABLE
            scope[PRINCIPAL_KEY] = principal
        return None
