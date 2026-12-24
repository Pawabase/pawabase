"""Realtime's tests. ``make_app`` builds the realtime routes on a stand-in platform, so limits can be set per test; ``api`` is the whole
service on a throwaway database in the instance's Postgres, with a fake idhub, tablo and Redis."""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import Any

import asyncpg
import fakeredis.aioredis as fakeredis
import httpx
import pytest
from gatekit import policy_auth, wire
from gatekit.testing import FakeIdhub
from sillo import SilloApp
from sillo.testclient import TestClient

os.environ["SILLO_ENV_FILE"] = ""

from realtime.app import create_app, register_routes  # noqa: E402
from realtime.connections.connection import Connection  # noqa: E402
from realtime.connections.identity import identify  # noqa: E402
from realtime.container import RealtimeService, housekeeping  # noqa: E402
from realtime.hub import Realtime  # noqa: E402
from realtime.settings import Settings  # noqa: E402

from tests.fake_tablo import FakeTablo  # noqa: E402
from tests.helpers import IDHUB, FakePlatform  # noqa: E402


class SettingsIdhub(FakeIdhub):
    """FakeIdhub plus the instance settings realtime reads."""

    def __init__(self) -> None:
        super().__init__()
        self.instance_settings: dict[str, Any] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        if request.url.path == "/platform/v1/settings":
            return httpx.Response(200, json={"project_name": "test", "settings": self.instance_settings, "auth": {}})
        return super().handle(request)


@pytest.fixture
def make_app():
    """``make_app(**settings)`` builds an app and yields nothing until used; every app made is closed at the end of the test."""
    opened: list[TestClient] = []

    def build(**overrides):
        settings = Settings(**overrides)
        kit = IDHUB.kit()
        fake = FakePlatform(kit)
        realtime = Realtime(settings, platform=fake)
        app = SilloApp(title="Realtime under test", trailing_slash="ignore")
        wire(app, service="realtime", kit=kit)
        tasks: list[asyncio.Task] = []

        @app.on_startup
        async def start() -> None:
            await realtime.start()
            tasks.append(asyncio.create_task(housekeeping(realtime, settings.sweep_interval)))

        @app.on_shutdown
        async def stop() -> None:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await realtime.stop()

        register_routes(app, realtime)
        client = TestClient(app)
        client.__enter__()
        opened.append(client)
        return client, settings, fake, realtime

    yield build
    for client in reversed(opened):
        client.__exit__(None, None, None)


@pytest.fixture
def realtime_app(make_app):
    return make_app()


# ── the whole service ────────────────────────────────────────────────────


def _admin_url() -> str | None:
    if url := os.environ.get("REALTIME_TEST_POSTGRES"):
        return url
    env = Path(__file__).resolve().parents[3] / ".env"
    if not env.exists():
        return None
    values = dict(line.split("=", 1) for line in env.read_text().splitlines() if "=" in line and not line.startswith("#"))
    return f"postgres://postgres:{values['POSTGRES_PASSWORD'].strip()}@127.0.0.1:24583/postgres"


async def _run(url: str, sql: str) -> None:
    connection = await asyncpg.connect(url)
    try:
        await connection.execute(sql)
    finally:
        await connection.close()


@pytest.fixture
async def database_url(tmp_path):
    if os.environ.get("PAWABASE_TEST_ENGINE") == "sqlite":
        yield f"sqlite://{tmp_path / 'sqlite'}"
        return
    admin = _admin_url()
    if not admin:
        pytest.skip("no Postgres for realtime's tests")
    name = "realtime_test_" + uuid.uuid4().hex[:10]
    await _run(admin, f'CREATE DATABASE "{name}"')
    yield admin.rsplit("/", 1)[0] + "/" + name
    await _run(admin, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


class Peer:
    """A subscriber's socket that only remembers what it was sent."""

    def __init__(self, name: str) -> None:
        self.id = name
        self.received: list[Any] = []
        self.sent: list[Any] = []

    def offer(self, envelope) -> bool:
        self.received.append(envelope.payload)
        return True

    async def send(self, message) -> None:
        self.sent.append(message)

    async def close(self) -> None:
        return None

    def is_idle(self, *, now: float | None = None) -> bool:
        return False


class Api:
    """The running service and the services around it."""

    def __init__(self, app, realtime: RealtimeService, idhub: SettingsIdhub, tablo: FakeTablo, http: httpx.AsyncClient, redis: Any) -> None:
        self.app, self.realtime, self.idhub, self.tablo, self.http, self.redis = app, realtime, idhub, tablo, http, redis
        self.realtime = realtime.realtime
        self._row = 0

    def user_headers(self, user: str, **claims: Any) -> dict[str, str]:
        return self.idhub.headers(user, **claims)

    @property
    def anon(self) -> dict[str, str]:
        return self.idhub.headers()

    @property
    def secret(self) -> dict[str, str]:
        return self.idhub.headers(secret=True)

    async def set_settings(self, settings: dict[str, Any]) -> None:
        """What idhub does when the instance's settings change."""
        self.idhub.instance_settings = settings
        self.realtime.instance.forget()
        self.realtime.forget_rules()

    async def connection(self, user: str | None, *, name: str | None = None, credential: dict[str, Any] | None = None, **fields: Any) -> Connection:
        raw = self.idhub.token(user) if user else None
        who = await identify(self.realtime.kit, raw)
        connection = Connection(
            peer=Peer(name or user or "anonymous"),
            user_id=who.user_id,
            role="anon",
            auth=who.auth if user else policy_auth(None),
            credential=credential or {"kind": "publishable"},
            api_key=self.anon["apikey"],
            token=raw,
            **fields,
        )
        self.realtime.connections[connection.id] = connection
        return connection

    # ── what tablo does when a row is written ────────────────────────────

    async def changed(self, resource: str, change: str, row: dict[str, Any], *, id: str | None = None) -> dict[str, Any]:
        definition = self.tablo.definitions[resource]
        hidden = {f["name"] for f in definition["fields"] if f.get("write_only")}
        record = {k: v for k, v in row.items() if k not in hidden}
        data = {"resource": resource, "change": change, "record": record, "events": True, "realtime": bool(definition.get("realtime"))}
        event = {"id": id or uuid.uuid4().hex, "type": f"{resource}.{change}", "actor": None, "data": data}
        await self.realtime.changes.handle(event)
        return event

    async def create(self, resource: str, owner: str, **fields: Any) -> dict[str, Any]:
        self._row += 1
        row = {"id": str(self._row), "owner_id": owner, **fields}
        self.tablo.rows[resource][row["id"]] = row
        await self.changed(resource, "created", row)
        return row

    async def update(self, resource: str, key: str, **fields: Any) -> None:
        self.tablo.rows[resource][key].update(fields)
        await self.changed(resource, "updated", self.tablo.rows[resource][key])

    async def delete(self, resource: str, key: str) -> None:
        await self.changed(resource, "deleted", self.tablo.rows[resource].pop(key))


@pytest.fixture
async def api(database_url):
    idhub, tablo = SettingsIdhub(), FakeTablo()
    redis = fakeredis.FakeRedis(decode_responses=True)
    settings = Settings(database_url=database_url, generate_schemas=True, run_workers=False, live_query_debounce=0.01, service_key=idhub.headers(secret=True)["apikey"], data_url="")
    from tests.memory import FakeTabloData

    realtime = RealtimeService(settings, kit=idhub.kit(redis=redis), redis=redis, data=FakeTabloData(tablo))
    app = create_app(settings, realtime=realtime)
    async with _lifespan(app), httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://realtime.test") as http:
        yield Api(app, realtime, idhub, tablo, http, redis)


class _lifespan:
    """Run the app's startup and shutdown around a test, in the test's own loop."""

    def __init__(self, app) -> None:
        self.app, self.inbox, self.outbox = app, asyncio.Queue(), asyncio.Queue()

    async def __aenter__(self) -> None:
        self.task = asyncio.create_task(self.app({"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, self.inbox.get, self.outbox.put))
        await self._step("startup")

    async def __aexit__(self, *_: object) -> None:
        await self._step("shutdown")
        await self.task

    async def _step(self, name: str) -> None:
        await self.inbox.put({"type": f"lifespan.{name}"})
        answer = await self.outbox.get()
        assert answer["type"] == f"lifespan.{name}.complete", answer
