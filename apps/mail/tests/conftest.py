"""Mail's harness: a throwaway database, a fake idhub and Redis, and stand-ins for control's secrets, idhub's settings and flowrun's flows."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from typing import Any
from urllib.parse import unquote

import asyncpg
import fakeredis.aioredis as fakeredis
import httpx
import pytest
from gatekit.testing import FakeIdhub
from sillo.testclient import AsyncTestClient
from tortoise.context import _current_context

from mail.app import create_app
from mail.container import Mail
from mail.settings import Settings
from mail.state import State, load

ADMIN_URL = os.environ.get("MAIL_TEST_POSTGRES")


class ServiceError(Exception):
    """A route answered with an error status."""

    def __init__(self, status: int, body: Any) -> None:
        super().__init__(f"answered {status}: {body}")
        self.status = status
        self.body = body


async def _run(sql: str) -> None:
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        await connection.execute(sql)
    finally:
        await connection.close()


@pytest.fixture
def database_url(tmp_path):
    if not ADMIN_URL:
        yield f"sqlite://{tmp_path / 'sqlite'}"
        return
    name = "mail_test_" + uuid.uuid4().hex[:10]
    asyncio.run(_run(f'CREATE DATABASE "{name}"'))
    yield ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    asyncio.run(_run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


class Others:
    """The rest of the instance. ``down`` names the services that do not answer."""

    def __init__(self) -> None:
        self.secrets: dict[str, str] = {}
        self.limits: dict[str, Any] = {}
        self.flows: list[dict[str, Any]] = []
        self.down: set[str] = set()

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.host in self.down:
            raise httpx.ConnectError("refused", request=request)
        path = request.url.path
        if path == "/platform/v1/settings":
            return httpx.Response(200, json={"settings": {"project_limits": self.limits}})
        if path == "/flows/v1/manage/flows":
            return httpx.Response(200, json={"data": self.flows})
        name = unquote(path.removeprefix("/env/v1/secrets/").removesuffix("/value"))
        return httpx.Response(200, json={"value": self.secrets[name]}) if name in self.secrets else httpx.Response(404, json={"detail": "no such secret"})


class Studio:
    """Calls the management routes with a secret key; an error status raises."""

    def __init__(self, http: AsyncTestClient, headers: dict[str, str]) -> None:
        self.http, self.headers = http, headers

    async def call(self, method: str, path: str, **kwargs: Any) -> Any:
        reply = await self.http.request(method, path, headers=self.headers, **kwargs)
        body = json.loads(reply.content) if reply.content else None
        if reply.status_code >= 400:
            raise ServiceError(reply.status_code, body)
        return body

    async def get(self, path: str, **kwargs: Any) -> Any:
        return await self.call("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> Any:
        return await self.call("POST", path, **kwargs)

    async def put(self, path: str, **kwargs: Any) -> Any:
        return await self.call("PUT", path, **kwargs)

    async def delete(self, path: str, **kwargs: Any) -> Any:
        return await self.call("DELETE", path, **kwargs)


class Api:
    def __init__(self, service: Mail, idhub: FakeIdhub, http: AsyncTestClient, others: Others) -> None:
        self.service, self.idhub, self.http, self.others = service, idhub, http, others
        self.settings, self.mail = service.settings, service.manager
        self.studio = Studio(http, idhub.headers(secret=True))

    async def state(self) -> State:
        return await load(self.service)


@pytest.fixture
def others() -> Others:
    return Others()


@pytest.fixture
def idhub() -> FakeIdhub:
    return FakeIdhub()


@pytest.fixture
def service(database_url, others, idhub, monkeypatch) -> Mail:
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    redis = fakeredis.FakeRedis(decode_responses=True)
    settings = Settings(database_url=database_url, generate_schemas=True, secret="test-secret", run_workers=False, cache_ttl=0, flowrun_url="http://flowrun")
    return Mail(settings, kit=idhub.kit(redis=redis), redis=redis, transport=httpx.MockTransport(others.handle))


@pytest.fixture
async def api(service, idhub, others):
    async with AsyncTestClient(create_app(service.settings, mail=service)) as http:
        token = _current_context.set(service.db._root_context)
        try:
            yield Api(service, idhub, http, others)
        finally:
            _current_context.reset(token)
