"""StorageApi's tests: a throwaway database in the instance's Postgres, a fake idhub, a fake Redis and files in memory."""

from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import fakeredis.aioredis as fakeredis
import httpx
import pytest
from gatekit.testing import SECRET, FakeIdhub
from sillo import SilloApp
from sillo.testclient import AsyncTestClient

os.environ.setdefault("SILLO_ENV_FILE", "")

from storage_api.app import create_app  # noqa: E402
from storage_api.container import StorageApi  # noqa: E402
from storage_api.settings import Settings  # noqa: E402

PUBLIC = "http://gateway.test"
MANAGE = "/storage/v1/manage"


def _admin_url() -> str | None:
    if url := os.environ.get("STORAGE_API_TEST_POSTGRES"):
        return url
    env = Path(__file__).resolve().parents[3] / ".env"
    if not env.exists():
        return None
    values = dict(line.split("=", 1) for line in env.read_text().splitlines() if "=" in line and not line.startswith("#"))
    return f"postgres://postgres:{values['POSTGRES_PASSWORD'].strip()}@127.0.0.1:24583/postgres"


ADMIN_URL = _admin_url()


async def _run(sql: str) -> None:
    connection = await asyncpg.connect(ADMIN_URL)
    try:
        await connection.execute(sql)
    finally:
        await connection.close()


@pytest.fixture
def database_url(tmp_path):
    if os.environ.get("PAWABASE_TEST_ENGINE") == "sqlite":
        yield f"sqlite://{tmp_path / 'sqlite'}"
        return
    if not ADMIN_URL:
        pytest.skip("no Postgres for storage_api's tests")
    name = "storage_api_test_" + uuid.uuid4().hex[:10]
    asyncio.run(_run(f'CREATE DATABASE "{name}"'))
    yield ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    asyncio.run(_run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


class ServiceError(Exception):
    def __init__(self, status: int, body: Any) -> None:
        super().__init__(f"{status}: {body}")
        self.status = status
        self.body = body


class Idhub(FakeIdhub):
    """FakeIdhub plus ``GET /platform/v1/settings``, which storage_api reads for plan limits."""

    def __init__(self) -> None:
        super().__init__()
        self.instance: dict[str, Any] = {"project_name": "test", "settings": {}, "auth": {}}

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/platform/v1/settings":
            self.calls.append(request.url.path)
            if self.down:
                return httpx.Response(503)
            return httpx.Response(200, json=self.instance)
        return super().handle(request)


class Studio:
    """The management API as Studio calls it: a secret key, JSON back, an error raised."""

    def __init__(self, http: AsyncTestClient, idhub: FakeIdhub) -> None:
        self.http = http
        self.idhub = idhub

    def headers(self) -> dict[str, str]:
        return self.idhub.headers(secret=True)

    async def request_raw(self, method: str, path: str, *, headers: dict[str, str] | None = None, **kwargs: Any) -> dict[str, Any]:
        reply = await self.http.request(method, path, headers={**self.headers(), **(headers or {})}, **kwargs)
        is_json = reply.content and reply.headers.get("content-type", "").startswith("application/json")
        return {"status": reply.status_code, "body": reply.json() if is_json else reply.text}

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        raw = await self.request_raw(method, path, **kwargs)
        if raw["status"] >= 400:
            raise ServiceError(raw["status"], raw["body"])
        return raw["body"]

    async def get(self, path: str, **kwargs: Any) -> Any:
        return await self._call("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> Any:
        return await self._call("POST", path, **kwargs)

    async def put(self, path: str, **kwargs: Any) -> Any:
        return await self._call("PUT", path, **kwargs)

    async def delete(self, path: str, **kwargs: Any) -> Any:
        return await self._call("DELETE", path, **kwargs)


@dataclass
class Api:
    app: SilloApp
    http: AsyncTestClient
    studio: Studio
    storage_api: StorageApi
    idhub: Idhub

    @property
    def settings(self) -> Settings:
        return self.storage_api.settings

    def context_headers(self, role: str = "anon") -> dict[str, str]:
        return self.idhub.headers(secret=role == "service")

    def user_headers(self, user_id: str = "1", **claims: Any) -> dict[str, str]:
        headers = self.idhub.headers(user=user_id, **claims)
        return {**headers, "Authorization": headers.pop("authorization")}

    async def plan(self, **limits: int) -> None:
        self.idhub.instance.setdefault("auth", {})["project_limits"] = limits
        self.storage_api.instance.forget()

    async def db(self, work: Any) -> Any:
        return await self.storage_api.in_db(work)

    def events(self, name: str) -> list[dict[str, Any]]:
        return [event for event in self.storage_api.events.memory if event["type"] == name]


@pytest.fixture
def overrides() -> dict[str, Any]:
    """Settings a test module changes."""
    return {}


@pytest.fixture
def outbound():
    """``httpx`` transport for storage_api's outbound calls."""
    return None


@pytest.fixture
async def api(database_url, overrides, outbound):
    idhub = Idhub()
    redis = fakeredis.FakeRedis(decode_responses=True)
    values = {"backend": "memory", "service_key": SECRET, "secret": "a-secret-for-tests-only", "public_url": PUBLIC}
    settings = Settings(database_url=database_url, generate_schemas=True, **values | overrides)
    storage_api = StorageApi(settings, kit=idhub.kit(redis=redis), redis=redis, transport=outbound)
    app = create_app(settings, storage_api=storage_api)
    # The lifespan is driven directly: pytest-asyncio runs a fixture's setup and teardown in different tasks, which anyio refuses.
    await app._startup()
    http = AsyncTestClient(app, base_url="http://api.test")
    held = Api(app=app, http=http, studio=Studio(http, idhub), storage_api=storage_api, idhub=idhub)
    try:
        yield held
    finally:
        await http.aclose()
        await app._shutdown()
