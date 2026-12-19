"""Delivery's harness: the app on the test's own event loop, so a test can call routes and code side by side."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import httpx
import pytest
from sillo.testclient import AsyncTestClient
from tortoise.context import _current_context

from nesto.app import create_app
from nesto.delivery.state import load

from .fakes import FakeInstance


class ServiceError(Exception):
    """A route answered with an error status."""

    def __init__(self, status: int, body: Any) -> None:
        super().__init__(f"answered {status}: {body}")
        self.status = status
        self.body = body


class Reply:
    """An httpx-like answer, whether it came from nesto or from a stand-in service."""

    def __init__(self, status_code: int, content: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self.text = content.decode("utf-8", "replace")

    def json(self) -> Any:
        import json

        return json.loads(self.content) if self.content else None


OWNED_ELSEWHERE = (
    "/resources",
    "/flows",
    "/routes",
    "/inbound-hooks",
    "/events",
)


def _elsewhere(path: str) -> str | None:
    parsed = urlparse(path)
    target = parsed.path
    if target.startswith("/rest/v1/") and target != "/rest/v1/bachs" and not target.startswith("/rest/v1/bachs/"):
        return "tablo"
    if any(part in target for part in OWNED_ELSEWHERE) and target.startswith("/platform/v1/"):
        if "/mail" in target or "/secrets" in target or "/integrations" in target or "/domains" in target:
            return None
        return "tablo" if "/resources" in target else "hustl"
    return None


class Http:
    """Calls nesto, and answers tablo's and hustl's paths from the stand-in so old tests keep their assertions."""

    def __init__(self, inner: AsyncTestClient, instance: FakeInstance, default_headers: dict[str, str] | None = None) -> None:
        self.inner, self.instance, self.default_headers = inner, instance, default_headers or {}

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = {**self.default_headers, **kwargs.pop("headers", {})}
        owner = _elsewhere(path)
        if owner:
            url = ("http://tablo:29653" if owner == "tablo" else "http://hustl:46093") + path
            request = httpx.Request(method, url, headers=headers, json=kwargs.get("json"), content=kwargs.get("content"), params=kwargs.get("params"))
            answer = self.instance.handle(request)
            return Reply(answer.status_code, answer.content, dict(answer.headers))
        return await self.inner.request(method, path, headers=headers, **kwargs)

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


class Studio:
    """Calls as the operator does, with the secret key; an error status raises."""

    def __init__(self, http: Http, headers: dict[str, str]) -> None:
        self.http, self.headers = http, headers

    async def call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self.http.request(method, path, headers={**self.headers, **kwargs.pop("headers", {})}, **kwargs)
        body = response.json() if response.content else None
        if response.status_code >= 400:
            raise ServiceError(response.status_code, body)
        return body

    async def get(self, path: str, **kwargs: Any) -> Any:
        return await self.call("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> Any:
        return await self.call("POST", path, **kwargs)

    async def put(self, path: str, **kwargs: Any) -> Any:
        return await self.call("PUT", path, **kwargs)

    async def patch(self, path: str, **kwargs: Any) -> Any:
        return await self.call("PATCH", path, **kwargs)

    async def delete(self, path: str, **kwargs: Any) -> Any:
        return await self.call("DELETE", path, **kwargs)


class Source:
    def __init__(self, tablo: Any, env: str) -> None:
        self.tablo, self.env = tablo, env

    async def fetch(self, sql: str) -> list[dict[str, Any]]:
        cursor = self.tablo._conn(self.env).execute(sql)
        return [{key: row[key] for key in row.keys()} for row in cursor.fetchall()]

    async def execute(self, sql: str) -> None:
        self.tablo._conn(self.env).execute(sql)
        self.tablo._conn(self.env).commit()


class EnvView:
    def __init__(self, instance: FakeInstance, env: str) -> None:
        self.instance, self.env = instance, env

    async def source(self) -> Source:
        return Source(self.instance.tablo, self.env)

    async def store(self, name: str) -> Any:
        return self


class Platform:
    """The bits of the old Platform the ported tests still touch."""

    def __init__(self, nesto: Any, instance: FakeInstance) -> None:
        self.nesto, self.instance = nesto, instance
        self.settings = nesto.settings

    @property
    def outbound(self) -> Any:
        return self.nesto.http

    @outbound.setter
    def outbound(self, client: Any) -> None:
        transport = getattr(client, "_transport", None) or getattr(client, "transport", None)
        handler = getattr(transport, "handler", None) or getattr(transport, "_handler", None)
        if handler is not None:
            self.instance.bachs = handler
        self.nesto.http = httpx.AsyncClient(timeout=15, transport=httpx.MockTransport(self.instance.handle))

    async def state(self, env: str) -> EnvView:
        return EnvView(self.instance, env)


class Api:
    def __init__(self, nesto: Any, kessi: Any, http: Http, instance: FakeInstance) -> None:
        self.nesto, self.kessi, self.http, self.instance = nesto, kessi, http, instance
        self.settings, self.mail = nesto.settings, nesto.mail
        self.platform = Platform(nesto, instance)
        self.studio = Studio(http, kessi.headers(secret=True))
        self.fake = None

    async def state(self, env: str = "development") -> Any:
        return await load(self.nesto, env)

    def user_headers(self, env: str = "development", user: str = "ada", **claims: Any) -> dict[str, str]:
        if "user_id" in claims:
            user = str(claims.pop("user_id"))
        return self.kessi.headers(user=user, env=env, **claims)

    def context_headers(self, env: str, role: str = "anon", scopes=()) -> dict[str, str]:
        return self.kessi.headers(env=env)

    async def drain(self, timeout: float = 5.0) -> None:
        return None


@pytest.fixture
def instance() -> FakeInstance:
    return FakeInstance()


@pytest.fixture
def outbound(instance):
    return httpx.MockTransport(instance.handle)


@pytest.fixture
async def api(nesto, kessi, instance):
    nesto.settings.delivery_cache_ttl = 0
    original = nesto.events.emit

    async def emit(env, type_, data, **kwargs):
        event = await original(env, type_, data, **kwargs)
        instance.hustl.remember(event)
        return event

    nesto.events.emit = emit  # type: ignore[method-assign]
    async with AsyncTestClient(create_app(nesto.settings, nesto=nesto)) as inner:
        token = _current_context.set(nesto.db._root_context)
        try:
            yield Api(nesto, kessi, Http(inner, instance), instance)
        finally:
            _current_context.reset(token)
            nesto.events.emit = original  # type: ignore[method-assign]
