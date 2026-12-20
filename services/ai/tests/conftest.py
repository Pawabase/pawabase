"""Ai's tests: a throwaway database with pgvector, a fake idhub, a fake Redis, and stand-ins for the other services."""

from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import asyncpg
import fakeredis.aioredis as fakeredis
import httpx
import pytest
from gatekit.testing import SECRET, FakeIdhub
from ai.app import create_app
from ai.container import Ai
from ai.platform.services import owner
from ai.settings import Settings
from sillo.testclient import AsyncTestClient

from tests.support.fakes import FakeInstance

os.environ.setdefault("SILLO_ENV_FILE", "")


def _admin_url() -> str | None:
    if url := os.environ.get("AI_TEST_POSTGRES"):
        return url
    env = Path(__file__).resolve().parents[3] / ".env"
    if not env.exists():
        return None
    values = dict(line.split("=", 1) for line in env.read_text().splitlines() if "=" in line and not line.startswith("#"))
    return f"postgres://postgres:{values['POSTGRES_PASSWORD'].strip()}@127.0.0.1:24583/postgres"


ADMIN_URL = _admin_url()


async def _run(url: str, *statements: str) -> None:
    connection = await asyncpg.connect(url)
    try:
        for sql in statements:
            await connection.execute(sql)
    finally:
        await connection.close()


class Idhub(FakeIdhub):
    def __init__(self) -> None:
        super().__init__()
        self.project_settings: dict[str, Any] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/platform/v1/settings":
            return httpx.Response(200, json={"project_name": "test", "settings": self.project_settings, "auth": {}})
        return super().handle(request)


@pytest.fixture
def database_url():
    if not ADMIN_URL:
        pytest.skip("no Postgres for ai's tests")
    name = "ai_test_" + uuid.uuid4().hex[:10]
    asyncio.run(_run(ADMIN_URL, f'CREATE DATABASE "{name}"'))
    url = ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    asyncio.run(_run(url, "CREATE EXTENSION IF NOT EXISTS vector"))
    yield url
    asyncio.run(_run(ADMIN_URL, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def idhub() -> Idhub:
    return Idhub()


@pytest.fixture
def instance(idhub) -> FakeInstance:
    return FakeInstance(idhub)


@pytest.fixture
def outbound(instance):
    return httpx.MockTransport(instance.handle)


@pytest.fixture
def settings(database_url, monkeypatch) -> Settings:
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    return Settings(
        database_url=database_url, generate_schemas=True, secret="test-secret", public_url="http://gateway.test",
        service_key=SECRET, run_workers=False, run_scheduler=False, app_env="testing", builder_enabled=True, data_url="",
    )


@pytest.fixture
def ai(settings, idhub, outbound, instance) -> Ai:
    redis = fakeredis.FakeRedis(decode_responses=True)
    from tests.memory import FakeInstanceData

    return Ai(settings, kit=idhub.kit(redis=redis), redis=redis, transport=outbound, data=FakeInstanceData(instance))


_OWNERS = {"resources": "/rest/v1/manage", "schemas": "/rest/v1/manage", "routes": "/rest/v1/manage", "flows": "/flows/v1/manage", "secrets": "/mail/v1/manage", "buckets": "/storage/v1/manage", "events": "/flows/v1/manage"}


def remap(path: str) -> str:
    """Tests address everything under one management prefix; send each area to the service that owns it."""
    if path.startswith("/ai/v1/manage/"):
        area = path[len("/ai/v1/manage/"):].split("/", 1)[0].split("?", 1)[0]
        if area in _OWNERS:
            return _OWNERS[area] + path[len("/ai/v1/manage"):]
    return path


class ServiceError(Exception):
    def __init__(self, status: int, body: Any) -> None:
        detail = body.get("detail") if isinstance(body, dict) else body
        super().__init__(f"ai answered {status}: {detail}")
        self.status = status
        self.body = body


class Studio:
    """Secret-key calls. Paths ai owns go to the app; everything else goes to the fake instance."""

    def __init__(self, http: AsyncTestClient, instance: FakeInstance) -> None:
        self.http = http
        self.instance = instance

    def headers(self) -> dict[str, str]:
        return {"apikey": SECRET}

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        path = remap(path)
        headers = {**self.headers(), **kwargs.pop("headers", {})}
        service = owner(path) if path.startswith("/") else "ai"
        if path.startswith("/ai/"):
            service = "ai"
        if service == "ai":
            response = await self.http.request(method, path, headers=headers, **kwargs)
            try:
                body = response.json()
            except ValueError:
                body = response.text
            if response.status_code >= 400:
                raise ServiceError(response.status_code, body)
            return body
        url = "http://instance.test" + path
        async with httpx.AsyncClient(transport=httpx.MockTransport(self.instance.handle), base_url="http://instance.test") as client:
            response = await client.request(method, url, headers=headers, **kwargs)
        try:
            body = response.json()
        except ValueError:
            body = response.text
        if response.status_code >= 400:
            raise ServiceError(response.status_code, body)
        if response.status_code == 204:
            return None
        return body

    async def request_raw(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        path = remap(path)
        headers = {**self.headers(), **kwargs.pop("headers", {})}
        service = owner(path)
        if service == "ai":
            response = await self.http.request(method, path, headers=headers, **kwargs)
        else:
            async with httpx.AsyncClient(transport=httpx.MockTransport(self.instance.handle), base_url="http://instance.test") as client:
                response = await client.request(method, "http://instance.test" + path, headers=headers, **kwargs)
        try:
            body = response.json()
        except ValueError:
            body = response.text
        return {"status": response.status_code, "body": body, "headers": dict(response.headers)}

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


class RoutedHttp:
    """The old app's HTTP client: ai's paths hit the app, everything else hits the fake instance."""

    def __init__(self, http: AsyncTestClient, instance: FakeInstance) -> None:
        self.http = http
        self.instance = instance

    def _ai(self, path: str) -> bool:
        if path.startswith("/ai/") or path.startswith("/healthz"):
            return True
        return owner(path) == "ai"

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        if self._ai(path.split("?", 1)[0]):
            return await self.http.request(method, path, **kwargs)
        headers = kwargs.pop("headers", {})
        async with httpx.AsyncClient(transport=httpx.MockTransport(self.instance.handle), base_url="http://instance.test") as client:
            return await client.request(method, "http://instance.test" + path, headers=headers, **kwargs)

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


@dataclass
class Api:
    app: Any
    http: AsyncTestClient
    studio: Studio
    settings: Settings
    platform: Ai
    idhub: Idhub
    instance: FakeInstance
    extra: dict[str, Any] = field(default_factory=dict)

    def context_headers(self, role: str = "anon", scopes=()) -> dict[str, str]:
        key = f"pb_{'sk' if role == 'service' else 'pk'}_test_{len(scopes)}_{'_'.join(sorted(scopes)).replace(':', '-').replace('*', 'all')}"
        self.idhub.keys[key] = {"role": role, "key_id": "test", "scopes": list(scopes)}
        return {"apikey": key}

    def user_headers(self, user_id: str = "1", roles=(), perms=(), email=None) -> dict[str, str]:
        claims: dict[str, Any] = {"roles": list(roles), "perms": list(perms)}
        if email is not None:
            claims["email"] = email
        return self.idhub.headers(user_id, **claims)

    async def drain(self, timeout: float = 5.0) -> None:
        await self.platform.jobs.drain()

    @property
    def events(self) -> list[dict[str, Any]]:
        return self.platform.events.memory


@pytest.fixture
async def api(ai, settings, idhub, instance):
    app = create_app(settings, ai=ai)
    instance.ai = ai
    await app._startup()
    http = AsyncTestClient(app, base_url="http://api.test")
    instance.http = http
    instance.ai = ai
    try:
        yield Api(app=app, http=RoutedHttp(http, instance), studio=Studio(http, instance), settings=settings, platform=ai, idhub=idhub, instance=instance)
    finally:
        await http.aclose()
        await app._shutdown()


async def plan(api, **limits):
    api.idhub.project_settings["project_limits"] = limits
    api.platform.registry.forget()
    return "development"
