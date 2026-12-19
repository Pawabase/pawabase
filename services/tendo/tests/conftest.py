"""Tendo's tests: a throwaway database in the instance's Postgres, a fake kessi, fake owners of definitions, and a memory backup store."""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import fakeredis.aioredis as fakeredis
import httpx
import pytest
from gatekit.testing import SECRET, FakeKessi
from sillo.storage.drivers.memory import MemoryDriver
from sillo.testclient import AsyncTestClient

from tendo.app import create_app
from tendo.container import Tendo
from tendo.settings import Settings

os.environ.setdefault("SILLO_ENV_FILE", "")
ENVS = ["development", "production"]
ADMIN_TOKEN = "tendo-test-token"
STATION_TOKEN = "agent-secret-for-tests-0123456789abcdef"
POOL = "pool-lagos-1"

IDENTITIES = {
    "format": 1,
    "roles": [{"name": "editor", "description": "", "permissions": ["posts:write"]}],
    "users": [{"id": 7, "email": "ada@example.com", "password": "hash", "roles": ["editor"]}],
    "orgs": [],
}


def _admin_url() -> str | None:
    if url := os.environ.get("TENDO_TEST_POSTGRES"):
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
            await connection.execute(sql)
    finally:
        await connection.close()


def on_database(url: str, name: str) -> str:
    return urlunsplit(urlsplit(url)._replace(path=f"/{name}"))


class Owners:
    """The other services as tendo sees them: registry, definitions, rows, people, metrics."""

    def __init__(self, kessi: FakeKessi) -> None:
        self.kessi = kessi
        self.envs: dict[str, dict[str, Any]] = {
            env: {"name": env, "is_default": env == ENVS[0], "project_name": "Shop", "settings": {}, "auth": {}}
            for env in ENVS
        }
        self.defs: dict[str, dict[str, dict[str, dict[str, Any]]]] = {env: {} for env in ENVS}
        self.rows: dict[str, dict[str, list[dict[str, Any]]]] = {env: {} for env in ENVS}
        self.identities = {env: json.loads(json.dumps(IDENTITIES)) for env in ENVS}
        self.restores: list[tuple[str, dict[str, Any], bool]] = []
        self.requests: dict[str, Any] = {"environments": {}, "top_failing_routes": [], "recent": []}
        self.jobs: dict[str, Any] = {
            "jobs": {"by_status": {}, "total": 0, "failure_rate": None, "waiting_or_running": 0, "top_failing": []},
            "failed_jobs_stored": 0,
            "flows": {"by_status": {}, "failure_rate": None},
            "webhooks": {"by_status": {}, "failure_rate": None},
            "workers": {"alive": 0, "known": 0, "kinds": []},
            "failed_by_env": {},
        }
        self.usage: dict[str, Any] = {}
        self.calls: list[httpx.Request] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        path = request.url.path
        host = request.url.host or ""
        if path in ("/.well-known/jwks.json", "/internal/v1/keys/resolve", "/internal/v1/tokens/exchange", "/access/v1/policies"):
            return self.kessi.handle(request)
        if path == "/platform/v1/envs" and request.method == "GET":
            return httpx.Response(200, json={"data": list(self.envs.values())})
        if path == "/platform/v1/envs" and request.method == "POST":
            body = json.loads(request.content or b"{}")
            name = body["name"]
            if name in self.envs:
                return httpx.Response(409, json={"detail": "exists"})
            self.envs[name] = {"name": name, "is_default": False, "project_name": body.get("project_name") or "", "settings": body.get("settings") or {}, "auth": {}}
            self.defs[name] = {}
            self.rows[name] = {}
            self.identities[name] = json.loads(json.dumps(IDENTITIES))
            self.kessi.envs.append(name)
            keys = {"publishable": "pb_pk_new", "secret": "pb_sk_new"} if body.get("default_keys") else {}
            return httpx.Response(201, json={**self.envs[name], "keys": keys})
        found = re.fullmatch(r"/platform/v1/envs/([^/]+)", path)
        if found:
            name = found.group(1)
            if name not in self.envs:
                return httpx.Response(404, json={"detail": f"environment {name!r} not found"})
            if request.method == "PATCH":
                body = json.loads(request.content or b"{}")
                env = self.envs[name]
                if "project_name" in body:
                    env["project_name"] = body["project_name"]
                if "settings" in body:
                    env["settings"] = body["settings"]
                if "auth" in body:
                    merged = {**(env.get("auth") or {}), **body["auth"]}
                    env["auth"] = {k: v for k, v in merged.items() if v is not None}
                return httpx.Response(200, json=env)
            return httpx.Response(200, json=self.envs[name])
        backup = re.fullmatch(r"/admin/v1/envs/([^/]+)/backup", path)
        if backup and request.method == "GET":
            return httpx.Response(200, json=self.identities.get(backup.group(1), IDENTITIES))
        restore = re.fullmatch(r"/admin/v1/envs/([^/]+)/restore", path)
        if restore and request.method == "POST":
            body = json.loads(request.content or b"{}")
            self.restores.append((restore.group(1), body.get("identities") or {}, bool(body.get("replace"))))
            return httpx.Response(200, json={"roles": 1, "users": {"created": 1, "updated": 0}, "organizations": 0, "warnings": ["w"]})
        if path == "/internal/v1/code-files":
            return httpx.Response(404, json={"detail": "not found"})
        if path == "/internal/v1/metrics/requests":
            return httpx.Response(200, json=self.requests)
        if path == "/internal/v1/metrics/usage":
            return httpx.Response(200, json=self.usage)
        if path.startswith("/internal/v1/traces/"):
            return httpx.Response(404, json={"detail": "not found"})
        if path == "/internal/v1/metrics/jobs":
            return httpx.Response(200, json=self.jobs)
        secrets = re.fullmatch(r"/platform/v1/envs/([^/]+)/secrets", path)
        if secrets:
            return httpx.Response(200, json={"data": []})
        owned = re.fullmatch(r"/platform/v1/envs/([^/]+)/([^/]+)(?:/([^/]+))?(?:/(export|import|migrate|records)(?:/([^/]+))?)?", path)
        if owned:
            return self._owned(request, owned)
        if "kessi" in host or path.startswith("/platform/v1/envs"):
            return self.kessi.handle(request)
        return httpx.Response(404, json={"detail": "not found"})

    def _owned(self, request: httpx.Request, found: re.Match[str]) -> httpx.Response:
        env, kind, name, action, record_id = found.group(1), found.group(2), found.group(3), found.group(4), found.group(5)
        if env not in self.envs:
            return httpx.Response(404, json={"detail": "not found"})
        store = self.defs.setdefault(env, {}).setdefault(kind, {})
        rows = self.rows.setdefault(env, {})
        natural = "slug" if kind == "inbound-hooks" else "name"
        if kind == "resources" and name and action == "export":
            data = list(rows.get(name) or [])
            limit = request.url.params.get("limit")
            if limit:
                data = data[: int(limit)]
            return httpx.Response(200, json={"resource": name, "data": data, "total": len(rows.get(name) or []), "truncated": False})
        if kind == "resources" and name and action == "import" and request.method == "POST":
            body = json.loads(request.content or b"{}")
            incoming = list(body.get("rows") or [])
            current = rows.setdefault(name, [])
            if body.get("mode") == "replace":
                current[:] = []
            by_id = {row.get("id"): i for i, row in enumerate(current) if row.get("id") is not None}
            for row in incoming:
                key = row.get("id")
                if body.get("mode") in ("upsert", "replace") and key in by_id:
                    current[by_id[key]] = dict(row)
                else:
                    current.append(dict(row))
                    if key is not None:
                        by_id[key] = len(current) - 1
            return httpx.Response(200, json={"created": len(incoming), "updated": 0, "failed": 0, "errors": [], "warnings": []})
        if kind == "resources" and name and action == "records":
            current = rows.setdefault(name, [])
            if request.method == "GET" and record_id is None:
                return httpx.Response(200, json={"data": current, "page": 1, "per_page": 100, "total": len(current)})
            if request.method == "POST" and record_id is None:
                body = json.loads(request.content or b"{}")
                made = {"id": (max((r.get("id") or 0) for r in current) + 1) if current else 1, **body}
                current.append(made)
                return httpx.Response(201, json=made)
            if record_id is not None:
                key = int(record_id) if str(record_id).isdigit() else record_id
                index = next((i for i, row in enumerate(current) if row.get("id") == key), None)
                if index is None:
                    return httpx.Response(404, json={"detail": "not found"})
                if request.method == "DELETE":
                    current.pop(index)
                    return httpx.Response(204)
                if request.method == "PATCH":
                    current[index] = {**current[index], **json.loads(request.content or b"{}")}
                    return httpx.Response(200, json=current[index])
        if request.method == "GET" and name is None:
            return httpx.Response(200, json={"data": list(store.values())})
        if request.method == "POST" and name is None:
            body = json.loads(request.content or b"{}")
            key = body.get(natural) or body.get("name")
            if key in store:
                return httpx.Response(409, json={"detail": "exists"})
            store[key] = body
            if kind == "resources":
                rows.setdefault(key, [])
            return httpx.Response(201, json=body)
        if name and request.method == "GET":
            if name not in store:
                return httpx.Response(404, json={"detail": "not found"})
            return httpx.Response(200, json=store[name])
        if name and request.method in ("PUT", "PATCH"):
            body = json.loads(request.content or b"{}")
            store[name] = {**store.get(name, {}), **body, natural: name}
            return httpx.Response(200, json=store[name])
        if name and request.method == "DELETE":
            store.pop(name, None)
            rows.pop(name, None)
            return httpx.Response(204)
        if name and action == "migrate":
            return httpx.Response(200, json={"ok": True})
        return httpx.Response(404, json={"detail": "not found"})


class Kessi(FakeKessi):
    def handle(self, request: httpx.Request) -> httpx.Response:
        return super().handle(request)


@pytest.fixture
def database_url():
    if not ADMIN_URL:
        pytest.skip("no Postgres for tendo's tests")
    name = "tendo_test_" + uuid.uuid4().hex[:10]
    asyncio.run(_run(f'CREATE DATABASE "{name}"'))
    yield on_database(ADMIN_URL, name)
    asyncio.run(_run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def kessi() -> Kessi:
    return Kessi(list(ENVS))


@pytest.fixture
def owners(kessi) -> Owners:
    return Owners(kessi)


@pytest.fixture
def outbound(owners):
    return httpx.MockTransport(owners.handle)


@pytest.fixture
def stores():
    held: dict[str, MemoryDriver] = {}

    def make(prefix: str) -> MemoryDriver:
        if prefix not in held:
            held[prefix] = MemoryDriver()
        return held[prefix]

    make.held = held  # type: ignore[attr-defined]
    return make


@pytest.fixture
def settings(database_url, monkeypatch) -> Settings:
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    return Settings(
        database_url=database_url,
        generate_schemas=True,
        secret="test-secret-0123456789abcdef",
        service_key=SECRET,
        admin_token=ADMIN_TOKEN,
        project_ref="local",
        run_workers=False,
        settle_seconds=0,
        database_admin_url=ADMIN_URL or "",
        databases="tendo",
        backup_encrypt=True,
        station_token=STATION_TOKEN,
        station_pool=POOL,
        station_url="",
        app_env="test",
        kessi_url="http://kessi.test",
        tablo_url="http://tablo.test",
        binx_url="http://binx.test",
        hustl_url="http://hustl.test",
        nesto_url="http://nesto.test",
        mindr_url="http://mindr.test",
        pingr_url="http://pingr.test",
    )


@pytest.fixture
def tendo(settings, kessi, outbound, stores) -> Tendo:
    redis = fakeredis.FakeRedis(decode_responses=True)
    return Tendo(settings, kit=kessi.kit(redis=redis), redis=redis, transport=outbound, drivers=stores)


class ServiceError(Exception):
    def __init__(self, status: int, body: Any) -> None:
        detail = body.get("detail") if isinstance(body, dict) else body
        super().__init__(f"tendo answered {status}: {detail}")
        self.status = status
        self.body = body


class Studio:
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
    platform: Tendo
    kessi: Kessi
    owners: Owners
    extra: dict[str, Any] = field(default_factory=dict)

    def agent_headers(self, token: str = ADMIN_TOKEN) -> dict[str, str]:
        return {"x-tendo-token": token}


@pytest.fixture
async def api(tendo, settings, kessi, owners):
    app = create_app(settings, tendo=tendo)
    await app._startup()
    http = AsyncTestClient(app, base_url="http://api.test")
    try:
        yield Api(app=app, http=http, studio=Studio(http), settings=settings, platform=tendo, kessi=kessi, owners=owners)
    finally:
        await tendo.settled()
        await http.aclose()
        await app._shutdown()


async def plan(api: Api, **limits: Any) -> None:
    for env in api.owners.envs.values():
        env["settings"] = {**(env.get("settings") or {}), "project_limits": limits}
    from tendo.instance.models import Project

    project = await Project.get_or_none(id=api.settings.project_ref)
    if project is None:
        await Project.create(id=api.settings.project_ref, name="Shop", slug=api.settings.project_ref, limits=limits)
    else:
        project.limits = limits
        await project.save(update_fields=["limits"])
