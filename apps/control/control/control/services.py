"""Calling the rest of the instance: which service answers a path, and a client that raises when one refuses.

The table follows ``CONTRACTS.md``. control's own routes (secrets, dashboards…) are called in-process, so one client reaches them all.
"""

from __future__ import annotations

from typing import Any

import httpx
from sillo import SilloApp

from control import manage
from control.container import Control
from control.manage import owner

#: Every service with a document of its own, in the order their paths are listed.
DOCUMENTED = ("idhub", "tablo", "storage_api", "realtime", "flowrun", "mail", "functions")


class ServiceError(Exception):
    """A service answered with an error. ``body`` is what it said."""

    def __init__(self, status: int, body: Any, *, service: str = "") -> None:
        super().__init__(f"{service} answered {status}: {body}")
        self.status = status
        self.body = body
        self.service = service


class Services:
    """The instance as one API. the key is control's own, so whoever asks must already be checked."""

    def __init__(self, n: Control) -> None:
        self.n = n
        #: How control reaches its own routes; set when the app is built. Tests swap it.
        self.own: httpx.AsyncBaseTransport | None = None
        self._own_http: httpx.AsyncClient | None = None
        self.app: SilloApp | None = None

    def mount(self, app: SilloApp) -> None:
        self.app = app
        self.own = self.own or httpx.ASGITransport(app=app)

    def _self_client(self) -> httpx.AsyncClient:
        if self._own_http is None:
            self._own_http = httpx.AsyncClient(transport=self.own, base_url="http://control.internal", timeout=120)
        return self._own_http

    async def send(
        self, method: str, path: str, *, service: str | None = None, key: str | None = None, headers: dict[str, str] | None = None, **kwargs: Any
    ) -> httpx.Response:
        """The service's answer as it is. *key* calls with another key than control's own."""
        service = service or owner(path)
        if service != "control" and not self.n.has(service):
            raise ServiceError(503, {"detail": f"{service} is turned off in this project"}, service=service)
        extra = {**(headers or {}), **({"apikey": key} if key else {})}
        kwargs.setdefault("timeout", 120)
        try:
            if service == "control":
                return await self._self_client().request(
                    method, manage.real_path("control", path), headers={"apikey": self.n.settings.service_key, **extra}, **kwargs
                )
            return await self.n.call(service, method, path, headers=extra, **kwargs)
        except httpx.TimeoutException as exc:
            raise ServiceError(504, {"detail": f"{service} did not answer in time"}, service=service) from exc
        except httpx.HTTPError as exc:
            raise ServiceError(502, {"detail": f"{service} could not be reached"}, service=service) from exc

    async def call(self, method: str, path: str, *, service: str | None = None, **kwargs: Any) -> Any:
        """The decoded answer. Raises :class:`ServiceError`."""
        reply = await self.send(method, path, service=service, **kwargs)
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


def services_of(n: Control) -> Services:
    """The one :class:`Services` of this control."""
    held = getattr(n, "_control_services", None)
    if held is None:
        held = Services(n)
        n._control_services = held
    return held
