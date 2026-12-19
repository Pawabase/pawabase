"""Mindr's tests: a throwaway database with pgvector, a fake kessi, a fake Redis, and stand-ins for the other services."""

from __future__ import annotations

import asyncio
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import asyncpg
import fakeredis.aioredis as fakeredis
import httpx
import pytest
from gatekit.testing import SECRET, FakeKessi
from mindr.app import create_app
from mindr.container import Mindr
from mindr.platform.services import owner
from mindr.settings import Settings
from sillo.testclient import AsyncTestClient

from tests.support.fakes import FakeInstance

os.environ.setdefault("SILLO_ENV_FILE", "")
ENVS = ["development", "production", "staging"]


def _admin_url() -> str | None:
    if url := os.environ.get("MINDR_TEST_POSTGRES"):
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


class Kessi(FakeKessi):
    def __init__(self, envs: list[str]) -> None:
        super().__init__(envs)
        self.settings: dict[str, dict[str, Any]] = {env: {} for env in envs}

    def handle(self, request: httpx.Request) -> httpx.Response:
        found = re.fullmatch(r"/platform/v1/envs/([^/]+)", request.url.path)
        if found:
            name = found.group(1)
            if name not in self.envs:
                return httpx.Response(404, json="not found")
            return httpx.Response(200, json={"name": name, "is_default": name == self.default, "settings": self.settings.get(name, {})})
        if request.url.path == "/platform/v1/envs" and request.method == "GET":
            return httpx.Response(200, json={"data": [{"name": n, "is_default": n == self.default, "settings": self.settings.get(n, {})} for n in self.envs]})
        return super().handle(request)


@pytest.fixture
def database_url():
    if not ADMIN_URL:
        pytest.skip("no Postgres for mindr's tests")
    name = "mindr_test_" + uuid.uuid4().hex[:10]
    asyncio.run(_run(ADMIN_URL, f'CREATE DATABASE "{name}"'))
    url = ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    asyncio.run(_run(url, "CREATE EXTENSION IF NOT EXISTS vector"))
    yield url
    asyncio.run(_run(ADMIN_URL, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def kessi() -> Kessi:
    return Kessi(list(ENVS))


@pytest.fixture
def instance(kessi) -> FakeInstance:
    return FakeInstance(kessi)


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
def mindr(settings, kessi, outbound, instance) -> Mindr:
    redis = fakeredis.FakeRedis(decode_responses=True)
    from tests.memory import FakeInstanceData

    return Mindr(settings, kit=kessi.kit(redis=redis), redis=redis, transport=outbound, data=FakeInstanceData(instance))


class ServiceError(Exception):
    def __init__(self, status: int, body: Any) -> None:
        detail = body.get("detail") if isinstance(body, dict) else body
        super().__init__(f"mindr answered {status}: {detail}")
        self.status = status
        self.body = body


class Studio:
    """Secret-key calls. Paths mindr owns go to the app; everything else goes to the fake instance."""

    def __init__(self, http: AsyncTestClient, instance: FakeInstance) -> None:
        self.http = http
        self.instance = instance

    def headers(self, env: str = "development") -> dict[str, str]:
        return {"apikey": SECRET, "x-environment": env}

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        found = re.match(r"^/platform/v1/envs/([^/]+)", path)
        env = found.group(1) if found else "development"
        headers = {**self.headers(env), **kwargs.pop("headers", {})}
        service = owner(path) if path.startswith("/") else "mindr"
        if path.startswith("/ai/"):
            service = "mindr"
        if service == "mindr":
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
        found = re.match(r"^/platform/v1/envs/([^/]+)", path)
        env = found.group(1) if found else "development"
        headers = {**self.headers(env), **kwargs.pop("headers", {})}
        service = owner(path)
        if service == "mindr":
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
    """The old app's HTTP client: mindr's paths hit the app, everything else hits the fake instance."""

    def __init__(self, http: AsyncTestClient, instance: FakeInstance) -> None:
        self.http = http
        self.instance = instance

    def _mindr(self, path: str) -> bool:
        if path.startswith("/ai/") or path.startswith("/healthz"):
            return True
        return owner(path) == "mindr"

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        if self._mindr(path.split("?", 1)[0]):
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
    platform: Mindr
    kessi: Kessi
    instance: FakeInstance
    extra: dict[str, Any] = field(default_factory=dict)

    def context_headers(self, env: str, role: str = "anon", scopes=()) -> dict[str, str]:
        key = f"pb_{'sk' if role == 'service' else 'pk'}_test_{len(scopes)}_{'_'.join(sorted(scopes)).replace(':', '-').replace('*', 'all')}"
        self.kessi.keys[key] = {"role": role, "key_id": "test", "scopes": list(scopes)}
        return {"apikey": key, "x-environment": env}

    def user_headers(self, env: str, user_id: str = "1", roles=(), perms=(), email=None) -> dict[str, str]:
        claims: dict[str, Any] = {"roles": list(roles), "perms": list(perms)}
        if email is not None:
            claims["email"] = email
        return self.kessi.headers(user_id, env=env, **claims)

    async def drain(self, timeout: float = 5.0) -> None:
        await self.platform.jobs.drain()

    @property
    def events(self) -> list[dict[str, Any]]:
        return self.platform.events.memory


@pytest.fixture
async def api(mindr, settings, kessi, instance):
    app = create_app(settings, mindr=mindr)
    instance.mindr = mindr
    await app._startup()
    http = AsyncTestClient(app, base_url="http://api.test")
    instance.http = http
    instance.mindr = mindr
    try:
        yield Api(app=app, http=RoutedHttp(http, instance), studio=Studio(http, instance), settings=settings, platform=mindr, kessi=kessi, instance=instance)
    finally:
        await http.aclose()
        await app._shutdown()


async def plan(api, **limits):
    api.kessi.settings.setdefault("development", {})["project_limits"] = limits
    api.platform.registry.forget("development")
    return "development"
