"""Studio's client of the instance: one call, routed to the service that owns the path."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nesto.container import Nesto
from nesto.control.services import ServiceError, decoded, owner, services_of

#: Who Studio is, on every forwarded call.
STUDIO_PROJECT_HEADER = "x-pawabase-project"


@dataclass
class CallContext:
    """The environment a Studio call is for. The service is reached with nesto's own key."""

    env: str
    role: str = "service"
    key_id: str = "studio"


class Core:
    """The instance as Studio sees it. Calls go out with nesto's secret key, in the environment the path names."""

    def __init__(self, n: Nesto) -> None:
        self.n = n
        self.services = services_of(n)

    def _env(self, path: str, context: Any = None) -> str:
        if context is not None and getattr(context, "env", None):
            return str(context.env)
        segments = [s for s in path.split("?", 1)[0].split("/") if s]
        if "envs" in segments:
            index = segments.index("envs")
            if index + 1 < len(segments) and segments[index + 1] not in ("",):
                return segments[index + 1]
        if segments[:2] == ["internal", "v1"] and len(segments) > 3 and segments[2] in ("realtime", "telemetry"):
            return segments[3]
        if segments[:2] == ["internal", "v1"] and segments[2:3] == ["gateway"]:
            return ""
        if segments[:2] == ["realtime", "v1"]:
            return ""
        return ""

    async def request(self, method: str, path: str, *, json: Any = None, params: Any = None, context: Any = None, headers: dict[str, str] | None = None, on_behalf_of: str | None = None, **kwargs: Any) -> Any:
        extra = dict(headers or {})
        if on_behalf_of:
            extra["x-pawabase-actor"] = on_behalf_of
        env = self._env(path, context) or kwargs.pop("env", "") or "development"
        body = await self.services.call(method, path, env=env, json=json, params=params, headers=extra, **kwargs)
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
        env = self._env(path, context) or "development"
        extra = dict(headers or {})
        send: dict[str, Any] = {"params": params, "headers": extra, **kwargs}
        if content is not None:
            send["content"] = content
        elif json is not None:
            send["json"] = json
        reply = await self.services.send(method, path, env=env, **send)
        body = decoded(reply)
        return {
            "status": reply.status_code,
            "headers": {k.lower(): v for k, v in reply.headers.items()},
            "body": body if not isinstance(body, (bytes, bytearray)) else None,
            "content": reply.content,
        }

    async def close(self) -> None:
        return None


def core_of(n: Nesto) -> Core:
    held = getattr(n, "_studio_core", None)
    if held is None:
        held = Core(n)
        n._studio_core = held
    return held


# Re-exported so copied modules can keep catching it.
__all__ = ["Core", "STUDIO_PROJECT_HEADER", "ServiceError", "core_of", "owner"]
