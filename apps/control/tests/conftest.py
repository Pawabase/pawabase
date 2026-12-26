"""Control's tests: a throwaway database in the instance's Postgres, a fake idhub and a fake Redis. Shared by every domain's folder."""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path

import asyncpg
import fakeredis.aioredis as fakeredis
import pytest
from gatekit.testing import FakeIdhub
from sillo.testclient import TestClient

from control.app import create_app
from control.container import Control
from control.observe import registry
from control.settings import Settings


@pytest.fixture(autouse=True)
def _no_project_cache(monkeypatch):
    """Control holds idhub's project settings for a few seconds; a test changes them and reads straight away."""
    monkeypatch.setattr(registry, "_TTL", 0.0)


def _admin_url() -> str | None:
    if url := os.environ.get("CONTROL_TEST_POSTGRES"):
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
        pytest.skip("no Postgres for control's tests")
    name = "control_test_" + uuid.uuid4().hex[:10]
    asyncio.run(_run(f'CREATE DATABASE "{name}"'))
    yield ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    asyncio.run(_run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def idhub() -> FakeIdhub:
    return FakeIdhub()


@pytest.fixture
def outbound():
    """``httpx`` transport for control's own calls. A test module overrides this fixture to answer them."""
    return None


@pytest.fixture
def control(database_url, idhub, outbound, monkeypatch) -> Control:
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    redis = fakeredis.FakeRedis(decode_responses=True)
    settings = Settings(database_url=database_url, generate_schemas=True, secret="test-secret", public_url="http://control.test", run_workers=False, mail_url="http://mail", functions_url="http://functions")
    return Control(settings, kit=idhub.kit(redis=redis), redis=redis, transport=outbound)


@pytest.fixture
def client(control):
    """``client.portal.call(control.in_db, coroutine_function)`` runs database work outside a request."""
    with TestClient(create_app(control.settings, control=control)) as c:
        yield c
