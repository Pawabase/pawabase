"""Idhub's tests run on a throwaway database in the instance's Postgres (``IDHUB_TEST_POSTGRES`` as an admin URL, or the repo's ``.env``).

Each test gets its own database, a publishable and a secret key, and an in-memory event bus and
mail outbox to read from.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import pytest
from idhub.app import create_app
from idhub.container import Idhub
from idhub.settings import Settings
from sillo.testclient import TestClient

ADMIN_TOKEN = "test-admin-token-0123456789"

#: The ``akz`` fixture and its harness, shared by every feature folder.
pytest_plugins = ["tests.support.harness"]


def _admin_url() -> str | None:
    if url := os.environ.get("IDHUB_TEST_POSTGRES"):
        return url
    env = Path(__file__).resolve().parents[3] / ".env"
    if env.exists():
        values = dict(line.split("=", 1) for line in env.read_text().splitlines() if "=" in line and not line.startswith("#"))
        return f"postgres://postgres:{values['POSTGRES_PASSWORD'].strip()}@127.0.0.1:24583/postgres"
    return None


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
        pytest.skip("no Postgres for idhub's tests")
    name = "idhub_test_" + uuid.uuid4().hex[:10]
    asyncio.run(_run(f'CREATE DATABASE "{name}"'))
    url = ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    # the project's layout (deploy/db/init.sh): idhub's tables live in the idhub schema, shared views in meta
    asyncio.run(_run(f'ALTER DATABASE "{name}" SET search_path = idhub, meta, public'))

    async def schemas() -> None:
        connection = await asyncpg.connect(url)
        try:
            await connection.execute("CREATE SCHEMA IF NOT EXISTS idhub; CREATE SCHEMA IF NOT EXISTS meta")
        finally:
            await connection.close()

    asyncio.run(schemas())
    yield url
    asyncio.run(_run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def settings(database_url, monkeypatch) -> Settings:
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    return Settings(
        database_url=database_url,
        generate_schemas=True,
        secret="test-secret-0123456789",
        admin_token=ADMIN_TOKEN,
        public_url="http://idhub.test",
        hash_workers=2,
    )


@pytest.fixture
def idhub(settings) -> Idhub:
    return Idhub(settings)


@pytest.fixture
def app(settings, idhub):
    return create_app(settings, idhub=idhub)


class Api:
    """A test client that remembers the instance's keys."""

    def __init__(self, client: TestClient, idhub: Idhub) -> None:
        self.client = client
        self.idhub = idhub
        self.pk = ""
        self.sk = ""

    def admin(self, method: str, path: str, **kwargs: Any):
        return self.client.request(method, path, headers={"x-idhub-admin": ADMIN_TOKEN, **kwargs.pop("headers", {})}, **kwargs)

    def public(self, method: str, path: str, *, token: str | None = None, **kwargs: Any):
        headers = {"apikey": self.pk, **kwargs.pop("headers", {})}
        if token:
            headers["authorization"] = f"Bearer {token}"
        return self.client.request(method, path, headers=headers, **kwargs)

    def service(self, method: str, path: str, **kwargs: Any):
        return self.client.request(method, path, headers={"apikey": self.sk, **kwargs.pop("headers", {})}, **kwargs)

    def configure(self, **auth: Any) -> dict[str, Any]:
        reply = self.admin("PATCH", "/platform/v1/settings", json={"auth": auth})
        assert reply.status_code == 200, reply.text
        return reply.json()

    def signup(self, email: str = "ada@example.com", password: str = "correct horse battery", **extra: Any) -> dict[str, Any]:
        reply = self.public("POST", "/auth/v1/signup", json={"email": email, "password": password, **extra})
        assert reply.status_code == 201, reply.text
        return reply.json()

    def signin(self, email: str = "ada@example.com", password: str = "correct horse battery", **extra: Any):
        return self.public("POST", "/auth/v1/token", json={"grant_type": "password", "email": email, "password": password, **extra})

    def events(self, kind: str) -> list[dict[str, Any]]:
        return self.idhub.events.of(kind)


@pytest.fixture
def api(app, idhub):
    with TestClient(app) as client:
        api = Api(client, idhub)
        reply = api.admin("PATCH", "/platform/v1/settings", json={"project_name": "Acme"})
        assert reply.status_code == 200, reply.text
        pk = api.admin("POST", "/platform/v1/keys", json={"name": "test publishable", "role": "publishable"})
        sk = api.admin("POST", "/platform/v1/keys", json={"name": "test secret", "role": "secret"})
        assert pk.status_code == 201, pk.text
        assert sk.status_code == 201, sk.text
        api.pk = pk.json()["key"]
        api.sk = sk.json()["key"]
        yield api
