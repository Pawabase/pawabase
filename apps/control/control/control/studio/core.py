"""Studio's client of the instance: one call, routed to the service that owns the path."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from control.container import Control
from control.control.services import ServiceError, decoded, owner, services_of

#: Who Studio is, on every forwarded call.
STUDIO_PROJECT_HEADER = "x-pawabase-project"


@dataclass
class CallContext:
    """Who a Studio call is made as. The service is reached with control's own key."""

    role: str = "service"
    key_id: str = "studio"


class Core:
    """The instance as Studio sees it. Calls go out with control's secret key, ."""

    def __init__(self, n: Control) -> None:
        self.n = n
        self.services = services_of(n)

    async def request(self, method: str, path: str, *, json: Any = None, params: Any = None, context: Any = None, headers: dict[str, str] | None = None, on_behalf_of: str | None = None, **kwargs: Any) -> Any:
        extra = dict(headers or {})
        if on_behalf_of:
            extra["x-pawabase-actor"] = on_behalf_of
        body = await self.services.call(method, path, json=json, params=params, headers=extra, **kwargs)
        return body

    async def get(self, path: str, **kwargs: Any) -> Any:
        return await self.request("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> Any:
        return await self.request("POST", path, **kwargs)

    async def request_raw(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Any = None,
        context: Any = None,
        headers: dict[str, str] | None = None,
        content: bytes | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        extra = dict(headers or {})
        send: dict[str, Any] = {"params": params, "headers": extra, **kwargs}
        if content is not None:
            send["content"] = content
        elif json is not None:
            send["json"] = json
        reply = await self.services.send(method, path, **send)
        body = decoded(reply)
        return {
            "status": reply.status_code,
            "headers": {k.lower(): v for k, v in reply.headers.items()},
            "body": body if not isinstance(body, (bytes, bytearray)) else None,
            "content": reply.content,
        }

    async def close(self) -> None:
        return None


def core_of(n: Control) -> Core:
    held = getattr(n, "_studio_core", None)
    if held is None:
        held = Core(n)
        n._studio_core = held
    return held


# Re-exported so copied modules can keep catching it.
__all__ = ["Core", "STUDIO_PROJECT_HEADER", "ServiceError", "core_of", "owner"]
