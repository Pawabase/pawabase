"""Calling the instance's management API as the MCP caller: the owning service, with that caller's key forwarded."""

from __future__ import annotations

from typing import Any

import httpx

from nesto.container import Nesto
from nesto.observe.mcp.routing import owner


def _parse(body: Any) -> Any:
    import json

    if not body:
        return {}
    try:
        return json.loads(body)
    except (TypeError, ValueError):
        return {"detail": body}


class ServiceError(Exception):
    """The callee answered with an error status."""

    def __init__(self, status: int, body: Any, *, service: str = "") -> None:
        detail = body.get("detail") if isinstance(body, dict) else body
        super().__init__(f"{service or 'service'} answered {status}: {detail}")
        self.status = status
        self.body = body
        self.service = service


class ServiceUnavailable(ServiceError):
    """The callee could not be reached."""

    def __init__(self, service: str, reason: str) -> None:
        super().__init__(503, {"detail": f"{service} is unavailable: {reason}"}, service=service)


class ServiceClient:
    """One MCP session's calls. *key* is the caller's own API key, so a key never does more through MCP than it could directly."""

    def __init__(
        self,
        n: Nesto,
        *,
        key: str,
        env: str,
        authorization: str | None = None,
        app: Any = None,
        timeout: float = 30.0,
    ) -> None:
        self.n = n
        self.key = key
        self.env = env
        self.authorization = authorization
        self.app = app
        self.timeout = timeout
        self._own: httpx.AsyncClient | None = None

    def _headers(self, env: str) -> dict[str, str]:
        headers = {"apikey": self.key, "x-environment": env or self.env}
        if self.authorization:
            headers["authorization"] = self.authorization
        return headers

    def _self(self) -> httpx.AsyncClient:
        if self._own is None:
            if self.app is None:
                raise ServiceUnavailable("nesto", "no application to call")
            self._own = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://nesto.internal", timeout=self.timeout)
        return self._own

    async def request(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: dict[str, Any] | None = None,
        context: Any = None,
        headers: dict[str, str] | None = None,
        **_: Any,
    ) -> Any:
        env = (context.env if context is not None else None) or self.env
        service = owner(path)
        sent = {**self._headers(env), **(headers or {})}
        kwargs: dict[str, Any] = {"headers": sent}
        if json is not None:
            kwargs["json"] = json
        if params:
            kwargs["params"] = {k: v for k, v in params.items() if v is not None}
        try:
            if service == "nesto":
                reply = await self._self().request(method, path, **kwargs)
            else:
                url = getattr(self.n.settings, f"{service}_url").rstrip("/") + path
                reply = await self.n.http.request(method, url, timeout=self.timeout, **kwargs)
        except httpx.HTTPError as exc:
            raise ServiceUnavailable(service, str(exc)) from exc
        return self._decode(reply.status_code, reply, service)

    def _decode(self, status: int, response: Any, service: str) -> Any:
        try:
            body = response.json()
        except ValueError:
            body = response.text
        if status >= 400:
            raise ServiceError(status, body, service=service)
        return body

    async def get(self, path: str, **kwargs: Any) -> Any:
        return await self.request("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> Any:
        return await self.request("POST", path, **kwargs)

    async def put(self, path: str, **kwargs: Any) -> Any:
        return await self.request("PUT", path, **kwargs)

    async def patch(self, path: str, **kwargs: Any) -> Any:
        return await self.request("PATCH", path, **kwargs)

    async def delete(self, path: str, **kwargs: Any) -> Any:
        return await self.request("DELETE", path, **kwargs)

    async def close(self) -> None:
        if self._own is not None:
            await self._own.aclose()
            self._own = None
