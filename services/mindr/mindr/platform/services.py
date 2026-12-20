"""Calling the rest of the instance: which service answers a path, and a client that raises when one refuses.

The table follows ``CONTRACTS.md``. Mindr's own routes are called in-process, so Pawa reaches every management route one way.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import httpx

if TYPE_CHECKING:
    from mindr.container import Mindr

#: Where each service keeps its management routes (``CONTRACTS.md``), and what Pawa calls them by.
MANAGE = {
    "tablo": "/rest/v1/manage", "binx": "/storage/v1/manage", "pingr": "/realtime/v1/manage", "hustl": "/flows/v1/manage",
    "mindr": "/ai/v1/manage", "tendo": "/agent/manage", "kessi": "/auth/v1/manage",
}  # fmt: skip
#: The first segment of a management path -> the prefix that serves it. Anything not named here is nesto's control plane.
SEGMENTS = {
    **dict.fromkeys(("keys", "policies", "settings"), "/platform/v1"),
    **dict.fromkeys(("auth",), "/auth/v1/manage"),
    **dict.fromkeys(("schemas", "transformers", "resources", "schema", "database", "types", "openapi", "connectors"), "/rest/v1/manage"),
    **dict.fromkeys(("buckets",), "/storage/v1/manage"),
    **dict.fromkeys(("realtime-channels", "push"), "/realtime/v1/manage"),
    **dict.fromkeys(
        (
            "routes", "flows", "flow-runs", "subscriptions", "webhooks", "webhook-deliveries", "inbound-hooks", "inbound-calls", "schedules", "events",
            "events-graph", "jobs", "failed-jobs", "queues",
        ),
        "/flows/v1/manage",
    ),
    **dict.fromkeys(("ai", "agents", "agent-tools", "agent-runs", "connections", "knowledge-bases", "builder"), "/ai/v1/manage"),
    **dict.fromkeys(("backup", "restore", "snapshots", "backup-schedule", "database-backups"), "/agent/manage"),
    **dict.fromkeys(("logs", "issues", "requests", "metrics", "observability", "audit", "advisor", "cache", "traces"), "/ops/v1/manage"),
    **dict.fromkeys(("mail", "mail-templates", "secrets", "domains", "integrations", "privacy"), "/mail/v1/manage"),
}  # fmt: skip
_CONTROL = "/studio/v1/manage"
#: The first segment of everything else -> who serves it.
_DATA = {"rest": "tablo", "storage": "binx", "realtime": "pingr", "push": "pingr", "flows": "hustl", "hooks": "hustl", "ai": "mindr",
         "auth": "kessi", "admin": "kessi", "access": "kessi", "platform": "kessi", "agent": "tendo", "ops": "nesto", "mail": "nesto",
         "studio": "nesto", "env": "nesto", "internal": "nesto"}  # fmt: skip


def managed(path: str) -> str:
    """The full path of a management route Pawa names by its area (``/resources/posts``)."""
    first = path.strip("/").split("/", 1)[0].split("?", 1)[0]
    return SEGMENTS.get(first, _CONTROL) + path


def owner(path: str) -> str:
    """The service that serves *path*."""
    segments = [s for s in path.split("?", 1)[0].split("/") if s]
    return _DATA.get(segments[0] if segments else "", "nesto")


def segment(value: Any) -> str:
    return quote(str(value), safe="")


class ServiceError(Exception):
    """The service answered with an error status. ``body`` is what it said."""

    def __init__(self, status: int, body: Any, *, service: str = "") -> None:
        detail = body.get("detail", body.get("message")) if isinstance(body, dict) else body
        super().__init__(f"{service or 'service'} answered {status}: {detail or body}")
        self.status = status
        self.body = body
        self.service = service

    @property
    def message(self) -> str:
        """What it said, as a sentence."""
        body = self.body
        if isinstance(body, dict):
            found = body.get("detail") or body.get("message") or body.get("error") or body
            if isinstance(found, dict):
                found = found.get("message") or found
            if isinstance(found, list):
                found = "; ".join(f"{'.'.join(map(str, d.get('loc', [])))}: {d.get('msg')}" if isinstance(d, dict) else str(d) for d in found)
            return str(found)
        return str(body)


class ServiceUnavailable(ServiceError):
    """The service could not be reached."""

    def __init__(self, service: str, reason: str) -> None:
        super().__init__(503, {"detail": f"{service} is unavailable: {reason}"}, service=service)


class Services:
    """The instance as one API, called with mindr's own secret key: whoever asks must already have been checked."""

    def __init__(self, platform: Mindr) -> None:
        self.platform = platform
        self._own: httpx.AsyncClient | None = None

    def _in_process(self) -> httpx.AsyncClient:
        if self._own is None:
            self._own = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.platform.app), base_url="http://mindr.internal", timeout=120)
        return self._own

    async def send(
        self, method: str, path: str, *, token: str = "", headers: dict[str, str] | None = None, service: str | None = None, **kwargs: Any
    ) -> httpx.Response:
        """One call. *token* is a person's access token: it goes along, so the service records (and where it checks, holds it to) them."""
        service = service or owner(path)
        settings = self.platform.settings
        sent = {"apikey": settings.service_key, **({"authorization": f"Bearer {token}"} if token else {}), **(headers or {})}
        if params := kwargs.get("params"):
            kwargs["params"] = {k: v for k, v in params.items() if v is not None}
        try:
            if service == "mindr":
                return await self._in_process().request(method, path, headers=sent, **kwargs)
            return await self.platform.http.request(method, getattr(settings, f"{service}_url").rstrip("/") + path, headers=sent, **kwargs)
        except httpx.HTTPError as error:
            raise ServiceUnavailable(service, str(error) or type(error).__name__) from error

    async def request(self, method: str, path: str, *, token: str = "", **kwargs: Any) -> Any:
        """The decoded answer. Raises :class:`ServiceError` on an error status."""
        answer = await self.send(method, path, token=token, **kwargs)
        if answer.status_code == 401 and token:
            # The person's token ran out while the work went on. What they may do was decided when it began.
            answer = await self.send(method, path, **kwargs)
        if not answer.content:
            body: Any = {}
        else:
            try:
                body = answer.json()
            except ValueError:
                body = answer.text
        if answer.status_code >= 400:
            raise ServiceError(answer.status_code, body, service=owner(path))
        return body


def _env_of(path: str) -> str:
    parts = [s for s in path.split("?", 1)[0].split("/") if s]
    if parts[:2] == ["platform", "v1"] and len(parts) > 3 and parts[2] == "envs":
        return parts[3]
    return ""


class ServiceClient:
    """The old in-process client, now routed by :func:`owner` to whichever service holds the path."""

    def __init__(self, platform: Mindr) -> None:
        self.platform = platform

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        return await self.platform.services.request(method, path, **kwargs)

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
