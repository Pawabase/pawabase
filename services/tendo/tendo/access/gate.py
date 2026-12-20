"""Who may call ``/agent/v1``: the platform with ``x-tendo-token``, or a live agent key (``Authorization: Bearer pbag_…`` or ``apikey``).

``read`` keys cannot change anything. These routes take no project key, so ``gatekit`` has no say in them.
"""

from __future__ import annotations

import hmac
from collections.abc import Awaitable, Callable
from typing import Any

from sillo import HttpContext, json

from tendo.access import keys
from tendo.container import tendo_of

PREFIX = "/agent/v1/"
PLATFORM = {"name": "platform", "role": "admin"}


async def agent_gate(ctx: HttpContext, call_next: Callable[[], Awaitable[Any]]) -> Any:
    if not ctx.scope.get("path", "").startswith(PREFIX):
        return await call_next()
    expected, given = tendo_of(ctx).settings.admin_token, ctx.headers.get("x-tendo-token")
    if given is not None:
        caller = PLATFORM if expected and hmac.compare_digest(given.encode(), expected.encode()) else None
    else:
        header = ctx.headers.get("authorization") or ""
        key = await keys.authenticate(header[7:] if header.lower().startswith("bearer ") else None)
        caller = {"name": key.name, "role": key.role} if key else None
    if caller is None:
        return json({"error": "invalid_api_key", "message": "a live agent API key is required"}, status_code=401)
    if caller["role"] != "admin" and ctx.method.upper() not in ("GET", "HEAD", "OPTIONS"):
        return json({"error": "forbidden", "message": "this key can only read"}, status_code=403)
    ctx.scope["tendo.caller"] = caller
    return await call_next()


class AgentKeyHeader:
    """Hands an agent key sent as ``apikey`` on as a bearer token, before ``gatekit`` refuses it for not being a project key."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["path"].startswith(PREFIX):
            headers = [(k, v) for k, v in scope["headers"] if k.lower() != b"apikey"]
            sent = next((v for k, v in scope["headers"] if k.lower() == b"apikey" and v.startswith(b"pbag_")), None)
            if sent and not any(k.lower() == b"authorization" for k, _ in headers):
                headers.append((b"authorization", b"Bearer " + sent))
            scope = {**scope, "headers": headers}
        await self.app(scope, receive, send)
