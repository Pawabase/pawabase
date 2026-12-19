"""Calling the rest of the instance: which service answers a path, and a client that raises when one refuses.

The table follows ``CONTRACTS.md``. nesto's own routes (mail, secrets, dashboards…) are called in-process, so one client reaches them all.
"""

from __future__ import annotations

from typing import Any

import httpx
from sillo import SilloApp

from nesto.container import Nesto

#: The first segment under ``/platform/v1/envs/{env}/`` -> who serves it. Anything else there is nesto's.
MANAGEMENT = {
    "kessi": ("", "keys", "policies", "auth"),
    "tablo": ("schemas", "transformers", "resources", "schema", "database", "types", "openapi", "connectors"),
    "binx": ("buckets",),
    "pingr": ("realtime-channels", "push"),
    "hustl": (
        "routes", "flows", "flow-runs", "subscriptions", "webhooks", "webhook-deliveries", "inbound-hooks", "inbound-calls", "schedules", "events",
        "events-graph", "jobs", "failed-jobs", "queues",
    ),
    "mindr": ("ai", "agents", "agent-tools", "agent-runs", "connections", "knowledge-bases", "builder"),
    "tendo": ("backup", "restore", "snapshots", "backup-schedule", "database-backups"),
}  # fmt: skip
_MANAGED_BY = {segment: service for service, segments in MANAGEMENT.items() for segment in segments}

#: ``/platform/v1/<segment>`` with no environment.
_INSTANCE_WIDE = {"key-scopes": "kessi", "retry-policies": "hustl", "blocks": "hustl", "flows": "hustl", "workers": "hustl"}

#: Prefix -> service, for everything outside ``/platform``. The first that fits wins.
PREFIXES: tuple[tuple[str, str], ...] = (
    ("/hooks/v1/sendly", "nesto"),
    ("/auth/v1", "kessi"), ("/admin/v1", "kessi"), ("/access/v1", "kessi"), ("/internal/v1/keys", "kessi"), ("/internal/v1/tokens", "kessi"),
    ("/rest", "tablo"), ("/schemas/v1", "tablo"), ("/internal/v1/sql", "tablo"), ("/internal/v1/search", "tablo"), ("/internal/v1/schema", "tablo"),
    ("/storage/v1", "binx"), ("/files/v1", "binx"),
    ("/realtime/v1", "pingr"), ("/internal/v1/publish", "pingr"), ("/internal/v1/realtime", "pingr"), ("/push/v1", "pingr"),
    ("/flows/v1", "hustl"), ("/hooks/v1", "hustl"), ("/internal/v1/jobs", "hustl"), ("/internal/v1/hook-secrets", "hustl"),
    ("/ai/v1", "mindr"), ("/agents", "mindr"), ("/agent-runs", "mindr"), ("/knowledge", "mindr"),
)  # fmt: skip

#: Every service with a document of its own, in the order their paths are listed.
DOCUMENTED = ("kessi", "tablo", "binx", "pingr", "hustl", "mindr", "tendo")


def owner(path: str) -> str:
    """The service that serves *path*."""
    segments = [s for s in path.split("?", 1)[0].split("/") if s]
    if segments[:2] == ["platform", "v1"]:
        rest = segments[2:]
        if rest[:1] == ["envs"]:
            if rest[2:4] == ["database", "backups"]:
                return "tendo"
            return _MANAGED_BY.get(rest[2] if len(rest) > 2 else "", "nesto")
        return _INSTANCE_WIDE.get(rest[0] if rest else "", "nesto")
    for prefix, service in PREFIXES:
        if path == prefix or path.startswith(prefix + "/") or (prefix == "/rest" and path.startswith("/rest/")):
            return service
    return "nesto"


class ServiceError(Exception):
    """A service answered with an error. ``body`` is what it said."""

    def __init__(self, status: int, body: Any, *, service: str = "") -> None:
        super().__init__(f"{service} answered {status}: {body}")
        self.status = status
        self.body = body
        self.service = service


class Services:
    """The instance as one API. ``env`` goes on each call; the key is nesto's own, so whoever asks must already be checked."""

    def __init__(self, n: Nesto) -> None:
        self.n = n
        #: How nesto reaches its own routes; set when the app is built. Tests swap it.
        self.own: httpx.AsyncBaseTransport | None = None
        self._own_http: httpx.AsyncClient | None = None
        self.app: SilloApp | None = None

    def mount(self, app: SilloApp) -> None:
        self.app = app
        self.own = self.own or httpx.ASGITransport(app=app)

    def _self_client(self) -> httpx.AsyncClient:
        if self._own_http is None:
            self._own_http = httpx.AsyncClient(transport=self.own, base_url="http://nesto.internal", timeout=120)
        return self._own_http

    async def send(
        self, method: str, path: str, *, env: str, service: str | None = None, key: str | None = None, headers: dict[str, str] | None = None, **kwargs: Any
    ) -> httpx.Response:
        """The service's answer as it is. *key* calls with another key than nesto's own."""
        service = service or owner(path)
        extra = {**(headers or {}), **({"apikey": key} if key else {})}
        kwargs.setdefault("timeout", 120)
        try:
            if service == "nesto":
                return await self._self_client().request(
                    method, path, headers={"apikey": self.n.settings.service_key, "x-environment": env, **extra}, **kwargs
                )
            return await self.n.call(service, method, path, env=env, headers=extra, **kwargs)
        except httpx.TimeoutException as exc:
            raise ServiceError(504, {"detail": f"{service} did not answer in time"}, service=service) from exc
        except httpx.HTTPError as exc:
            raise ServiceError(502, {"detail": f"{service} could not be reached"}, service=service) from exc

    async def call(self, method: str, path: str, *, env: str, service: str | None = None, **kwargs: Any) -> Any:
        """The decoded answer. Raises :class:`ServiceError`."""
        reply = await self.send(method, path, env=env, service=service, **kwargs)
        body = decoded(reply)
        if reply.status_code >= 400:
            raise ServiceError(reply.status_code, body, service=service or owner(path))
        return body

    async def close(self) -> None:
        if self._own_http is not None:
            await self._own_http.aclose()


def decoded(reply: httpx.Response) -> Any:
    if not reply.content:
        return None
    try:
        return reply.json()
    except ValueError:
        return reply.text


def services_of(n: Nesto) -> Services:
    """The one :class:`Services` of this nesto."""
    held = getattr(n, "_control_services", None)
    if held is None:
        held = Services(n)
        n._control_services = held
    return held
