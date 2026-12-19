"""Calling the instance's other services with tendo's own secret key."""

from __future__ import annotations

from typing import Any

import httpx

from tendo.settings import Settings

#: Says a call puts a backup back, so the owner keeps ids, nulls and secrets as given (``CONTRACTS.md``, "Asked for").
RESTORING = {"x-pawabase-origin": "restore"}


class ServiceError(Exception):
    """A service refused, or did not answer (``status`` 0). The message is safe to show."""

    def __init__(self, service: str, status: int, message: str) -> None:
        super().__init__(f"{service}: {message}" if message else f"{service} answered {status}")
        self.service = service
        self.status = status
        self.reason = message


def _reason(reply: httpx.Response) -> str:
    try:
        body = reply.json()
    except ValueError:
        return f"answered {reply.status_code}"
    if isinstance(body, dict):
        body = body.get("message") or body.get("detail") or body.get("error") or body
    if isinstance(body, dict):
        body = body.get("message") or body
    return str(body)[:300]


class Services:
    def __init__(self, settings: Settings, http: httpx.AsyncClient) -> None:
        self.settings = settings
        self.http = http

    async def call(self, service: str, method: str, path: str, *, env: str | None = None, headers: dict[str, str] | None = None, **kwargs: Any) -> Any:
        """The JSON answer (``None`` when empty). Raises :class:`ServiceError` for anything but a 2xx."""
        url = getattr(self.settings, f"{service}_url").rstrip("/") + path
        sent = {"apikey": self.settings.service_key, **({"x-environment": env} if env else {}), **(headers or {})}
        try:
            reply = await self.http.request(method, url, headers=sent, **kwargs)
        except httpx.HTTPError as exc:
            raise ServiceError(service, 0, f"could not be reached ({type(exc).__name__})") from exc
        if reply.status_code >= 300:
            raise ServiceError(service, reply.status_code, _reason(reply))
        if not reply.content:
            return None
        try:
            return reply.json()
        except ValueError as exc:
            raise ServiceError(service, reply.status_code, "did not answer JSON") from exc

    # ── the registry of environments, which kessi keeps ─────────────────────

    async def environments(self) -> list[dict[str, Any]]:
        return (await self.call("kessi", "GET", "/platform/v1/envs"))["data"]

    async def environment(self, env: str) -> dict[str, Any]:
        return await self.call("kessi", "GET", f"/platform/v1/envs/{env}", env=env)

    async def update_environment(self, env: str, **changes: Any) -> dict[str, Any]:
        """``settings`` replaces the whole section, ``auth`` is merged (``None`` removes a key). Nothing given republishes it."""
        return await self.call("kessi", "PATCH", f"/platform/v1/envs/{env}", env=env, json=changes)
