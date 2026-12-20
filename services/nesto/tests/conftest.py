"""Nesto's tests: a throwaway database in the instance's Postgres, a fake kessi and a fake Redis. Shared by every domain's folder."""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path

import asyncpg
import fakeredis.aioredis as fakeredis
import pytest
from gatekit.testing import FakeKessi
from sillo.testclient import TestClient

from nesto.app import create_app
from nesto.container import Nesto
from nesto.observe import registry
from nesto.settings import Settings


@pytest.fixture(autouse=True)
def _no_project_cache(monkeypatch):
    """Nesto holds kessi's project settings for a few seconds; a test changes them and reads straight away."""
    monkeypatch.setattr(registry, "_TTL", 0.0)


def _admin_url() -> str | None:
    if url := os.environ.get("NESTO_TEST_POSTGRES"):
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
def database_url():
    if not ADMIN_URL:
        pytest.skip("no Postgres for nesto's tests")
    name = "nesto_test_" + uuid.uuid4().hex[:10]
    asyncio.run(_run(f'CREATE DATABASE "{name}"'))
    yield ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    asyncio.run(_run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def kessi() -> FakeKessi:
    return FakeKessi()


@pytest.fixture
def outbound():
    """``httpx`` transport for nesto's own calls. A test module overrides this fixture to answer them."""
    return None


@pytest.fixture
def nesto(database_url, kessi, outbound, monkeypatch) -> Nesto:
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    redis = fakeredis.FakeRedis(decode_responses=True)
    settings = Settings(database_url=database_url, generate_schemas=True, secret="test-secret", public_url="http://nesto.test", run_workers=False)
    return Nesto(settings, kit=kessi.kit(redis=redis), redis=redis, transport=outbound)


@pytest.fixture
def client(nesto):
    """``client.portal.call(nesto.in_db, coroutine_function)`` runs database work outside a request."""
    with TestClient(create_app(nesto.settings, nesto=nesto)) as c:
        yield c
