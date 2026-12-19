"""Tablo's tests: a throwaway database in the instance's Postgres (definitions and every environment's data schema), a fake kessi and
a fake Redis. The ``api`` fixture gives the old server's test harness its old names, so the ported tests read as they did."""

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
from sillo.testclient import AsyncTestClient

from tablo.app import create_app
from tablo.container import Tablo
from tablo.settings import Settings

os.environ.setdefault("SILLO_ENV_FILE", "")
ENVS = ["development", "production", "staging"]


def _admin_url() -> str | None:
    if url := os.environ.get("TABLO_TEST_POSTGRES"):
        return url
    env = Path(__file__).resolve().parents[3] / ".env"
    if not env.exists():
        return None
    values = dict(line.split("=", 1) for line in env.read_text().splitlines() if "=" in line and not line.startswith("#"))
    return f"postgres://postgres:{values['POSTGRES_PASSWORD'].strip()}@127.0.0.1:24583/postgres"


ADMIN_URL = _admin_url()


async def _run(*statements: str) -> None:
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        for sql in statements:
            try:
                await connection.execute(sql)
            except asyncpg.PostgresError:
                if not sql.startswith("DROP ROLE"):
                    raise
    finally:
        await connection.close()


async def _sql_roles() -> list[str]:
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        return [row["rolname"] for row in await connection.fetch("SELECT rolname FROM pg_roles WHERE rolname LIKE 'pb_sql_%'")]
    finally:
        await connection.close()


class Kessi(FakeKessi):
    """FakeKessi that also answers the registry (``/platform/v1/envs/{name}``), with settings a test may change."""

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
        return super().handle(request)


@pytest.fixture
def database_url():
    if not ADMIN_URL:
        pytest.skip("no Postgres for tablo's tests")
    name = "tablo_test_" + uuid.uuid4().hex[:10]
    before = set(asyncio.run(_sql_roles()))
    asyncio.run(_run(f'CREATE DATABASE "{name}"'))
    yield ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    asyncio.run(_run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
    made = set(asyncio.run(_sql_roles())) - before
    asyncio.run(_run(*[f'DROP ROLE IF EXISTS "{role}"' for role in made]))


@pytest.fixture
def kessi() -> Kessi:
    return Kessi(list(ENVS))


@pytest.fixture
def outbound():
    """``httpx`` transport for tablo's calls to other services. A test module overrides it to answer them."""
    return httpx.MockTransport(lambda request: httpx.Response(404, json="not found"))


@pytest.fixture
def settings(database_url, monkeypatch) -> Settings:
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    return Settings(database_url=database_url, generate_schemas=True, secret="test-secret", public_url="http://gateway.test",
                    service_key=SECRET, run_workers=False, change_capture=False, env_state_ttl=0)  # fmt: skip


@pytest.fixture
def tablo(settings, kessi, outbound) -> Tablo:
    redis = fakeredis.FakeRedis(decode_responses=True)
    return Tablo(settings, kit=kessi.kit(redis=redis), redis=redis, transport=outbound)


class ServiceError(Exception):
    """The old ServiceClient's error: the callee answered with an error status."""

    def __init__(self, status: int, body: Any) -> None:
        detail = body.get("detail") if isinstance(body, dict) else body
        super().__init__(f"tablo answered {status}: {detail}")
        self.status = status
        self.body = body


class Studio:
    """What Studio was in the old tests: secret-key calls that answer the parsed body, or raise :class:`ServiceError`."""

    def __init__(self, http: AsyncTestClient) -> None:
        self.http = http

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        found = re.match(r"^/platform/v1/envs/([^/]+)", path)
        headers = {"apikey": SECRET, **({"x-environment": found.group(1)} if found else {}), **kwargs.pop("headers", {})}
        response = await self.http.request(method, path, headers=headers, **kwargs)
        try:
            body = response.json()
        except ValueError:
            body = response.text
        if response.status_code >= 400:
            raise ServiceError(response.status_code, body)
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


@dataclass
class Api:
    app: Any
    http: AsyncTestClient
    studio: Studio
    settings: Settings
    platform: Tablo
    kessi: Kessi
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

    @property
    def events(self) -> list[dict[str, Any]]:
        return self.platform.events.memory


@pytest.fixture
async def api(tablo, settings, kessi):
    app = create_app(settings, tablo=tablo)
    # The lifespan is driven directly: pytest-asyncio runs fixture setup and teardown in different tasks, which anyio refuses.
    await app._startup()
    http = AsyncTestClient(app, base_url="http://api.test")
    try:
        yield Api(app=app, http=http, studio=Studio(http), settings=settings, platform=tablo, kessi=kessi)
    finally:
        await http.aclose()
        await app._shutdown()
