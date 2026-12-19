"""Hustl's tests: a throwaway database in the instance's Postgres, a fake kessi, a fake Redis, and one fake transport for the other services."""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote

import asyncpg
import fakeredis.aioredis as fakeredis
import httpx
import pytest
from gatekit.testing import SECRET, FakeKessi
from hustl.app import create_app
from hustl.container import PLATFORM_QUEUES, Hustl
from hustl.jobs.models import JobRun
from hustl.settings import Settings
from rows import MemoryData
from sillo.testclient import AsyncTestClient

os.environ.setdefault("SILLO_ENV_FILE", "")
ENVS = ["development", "production", "staging"]


def _admin_url() -> str | None:
    if url := os.environ.get("HUSTL_TEST_POSTGRES"):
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


class Kessi(FakeKessi):
    """FakeKessi that also answers the registry, keys and auth settings."""

    def __init__(self, envs: list[str]) -> None:
        super().__init__(envs)
        self.settings: dict[str, dict[str, Any]] = {env: {} for env in envs}
        self.auth: dict[str, dict[str, Any]] = {env: {} for env in envs}
        self.users: dict[str, dict[str, Any]] = {}
        self.issued: dict[str, dict[str, Any]] = {}
        self._next_key = 1

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        found = re.fullmatch(r"/platform/v1/envs/([^/]+)", path)
        if found:
            name = found.group(1)
            if name not in self.envs:
                return httpx.Response(404, json="not found")
            if method == "PATCH":
                body = json.loads(request.content or b"{}")
                if "auth" in body:
                    self.auth[name] = {**self.auth.get(name, {}), **body["auth"]}
                if "settings" in body:
                    self.settings[name] = {**self.settings.get(name, {}), **body["settings"]}
            return httpx.Response(200, json={"name": name, "is_default": name == self.default, "settings": self.settings.get(name, {}), "auth": self.auth.get(name, {})})
        keys = re.fullmatch(r"/platform/v1/envs/([^/]+)/keys(?:/([^/]+)(/revoke)?)?", path)
        if keys:
            env, key_id, revoke = keys.group(1), keys.group(2), keys.group(3)
            if method == "POST" and key_id is None:
                body = json.loads(request.content or b"{}")
                raw = f"pb_sk_test_{self._next_key}"
                self._next_key += 1
                row = {"id": f"k{self._next_key}", "key": raw, "name": body.get("name"), "role": "service" if body.get("role") == "secret" else body.get("role") or "anon", "scopes": body.get("scopes") or [], "environments": [env]}
                self.keys[raw] = {"role": row["role"], "key_id": row["id"], "scopes": row["scopes"], "environments": [env]}
                self.issued[row["id"]] = row
                return httpx.Response(201, json=row)
            if method == "POST" and revoke:
                row = self.issued.get(key_id)
                if row is None:
                    return httpx.Response(404, json="not found")
                self.keys.pop(row["key"], None)
                return httpx.Response(200, json={"id": key_id, "revoked": True})
        user = re.fullmatch(r"/admin/v1/envs/([^/]+)/users/([^/]+)", path)
        if user:
            found_user = self.users.get(user.group(2))
            return httpx.Response(200, json=found_user) if found_user else httpx.Response(404, json="not found")
        return super().handle(request)


class FakeTablo:
    """In-memory tables, records, SQL and search, answering the calls hustl makes to tablo."""

    def __init__(self) -> None:
        self.resources: dict[str, dict[str, dict[str, Any]]] = {env: {} for env in ENVS}
        self.records: dict[str, dict[str, dict[str, dict[str, Any]]]] = {env: {} for env in ENVS}
        self.schemas: dict[str, dict[str, list[dict[str, Any]]]] = {env: {} for env in ENVS}
        self.next_id = 1
        self.events: list[dict[str, Any]] = []

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        env = request.headers.get("x-environment") or "development"
        method = request.method
        listed = re.fullmatch(r"/platform/v1/envs/([^/]+)/resources", path)
        if listed and method == "GET":
            env = listed.group(1)
            return httpx.Response(200, json={"data": list(self.resources.get(env, {}).values())})
        created = re.fullmatch(r"/platform/v1/envs/([^/]+)/resources", path)
        if created and method == "POST":
            env = created.group(1)
            body = json.loads(request.content or b"{}")
            body.setdefault("primary_key", "id")
            body.setdefault("events", True)
            self.resources.setdefault(env, {})[body["name"]] = body
            self.records.setdefault(env, {}).setdefault(body["name"], {})
            return httpx.Response(201, json=body)
        migrate = re.fullmatch(r"/platform/v1/envs/([^/]+)/resources/([^/]+)/migrate", path)
        if migrate and method == "POST":
            return httpx.Response(200, json={"ok": True})
        schemas = re.fullmatch(r"/platform/v1/envs/([^/]+)/schemas", path)
        if schemas and method == "GET":
            env = schemas.group(1)
            return httpx.Response(200, json={"data": [{"name": name, "fields": fields} for name, fields in self.schemas.get(env, {}).items()]})
        records = re.fullmatch(r"/platform/v1/envs/([^/]+)/resources/([^/]+)/records(?:/([^/]+))?", path)
        if records:
            env, resource, record_id = records.group(1), unquote(records.group(2)), records.group(3)
            return self._records(method, env, resource, record_id, request)
        rest = re.fullmatch(r"/rest/v1/([^/]+)(?:/([^/]+))?", path)
        if rest and rest.group(1) not in ("x",):
            resource, record_id = unquote(rest.group(1)), rest.group(2)
            if resource in self.resources.get(env, {}):
                return self._records(method, env, resource, record_id, request)
        if path == "/internal/v1/sql" and method == "POST":
            return httpx.Response(200, json={"columns": [], "rows": [], "row_count": 0})
        if path == "/internal/v1/search" and method == "POST":
            return httpx.Response(200, json={"data": []})
        if path == "/internal/v1/transaction" and method == "POST":
            body = json.loads(request.content or b"{}")
            results = []
            for op in body.get("operations") or []:
                results.append(self._apply(env, op))
            return httpx.Response(200, json={"results": results})
        return None

    def _records(self, method: str, env: str, resource: str, record_id: str | None, request: httpx.Request) -> httpx.Response:
        store = self.records.setdefault(env, {}).setdefault(resource, {})
        key = (self.resources.get(env, {}).get(resource) or {}).get("primary_key") or "id"
        if method == "GET" and record_id is None:
            params = parse_qs(request.url.query.decode() if isinstance(request.url.query, bytes) else str(request.url.query))
            rows = list(store.values())
            for name, values in params.items():
                if name in ("page", "per_page", "sort", "limit", "offset"):
                    continue
                rows = [row for row in rows if str(row.get(name)) == values[0]]
            page = int((params.get("page") or ["1"])[0])
            per_page = int((params.get("per_page") or ["50"])[0])
            start = (page - 1) * per_page
            return httpx.Response(200, json={"data": rows[start : start + per_page], "total": len(rows)})
        if method == "GET" and record_id is not None:
            found = store.get(record_id) or next((row for row in store.values() if str(row.get(key)) == record_id), None)
            return httpx.Response(200, json=found) if found else httpx.Response(404, json="no such record")
        if method == "POST" and record_id is None:
            body = json.loads(request.content or b"{}")
            if key not in body:
                body[key] = str(self.next_id)
                self.next_id += 1
            store[str(body[key])] = body
            self.events.append({"env": env, "name": f"{resource}.created", "payload": {"resource": resource, "change": "created", "record": body, "events": True, "realtime": False}})
            return httpx.Response(201, json=body)
        if method in ("PATCH", "PUT") and record_id is not None:
            found = store.get(record_id)
            if found is None:
                return httpx.Response(404, json="no such record")
            found.update(json.loads(request.content or b"{}"))
            self.events.append({"env": env, "name": f"{resource}.updated", "payload": {"resource": resource, "change": "updated", "record": found, "events": True, "realtime": False}})
            return httpx.Response(200, json=found)
        if method == "DELETE" and record_id is not None:
            found = store.pop(record_id, None)
            return httpx.Response(200, json=found or {}) if found else httpx.Response(404, json="no such record")
        return httpx.Response(404, json="not found")

    def _apply(self, env: str, op: dict[str, Any]) -> Any:
        kind, resource, record_id, data = op.get("op"), op.get("resource"), op.get("id"), op.get("data") or {}
        store = self.records.setdefault(env, {}).setdefault(resource, {})
        if kind == "create":
            return json.loads(self._records("POST", env, resource, None, httpx.Request("POST", "http://tablo.test", content=json.dumps(data))).content)
        if kind == "update":
            found = store.get(str(record_id))
            if found:
                found.update(data)
            return found
        if kind == "increment":
            found = store.get(str(record_id))
            if found:
                for name, amount in data.items():
                    found[name] = (found.get(name) or 0) + amount
            return found
        if kind == "delete":
            return store.pop(str(record_id), None)
        return None


class FakeOthers:
    """nesto, mindr, binx and pingr."""

    def __init__(self) -> None:
        self.secrets: dict[str, str] = {}
        self.mail: list[dict[str, Any]] = []
        self.published: list[dict[str, Any]] = []
        self.objects: dict[str, bytes] = {}
        self.mindr: dict[str, Any] = {}
        self.models: dict[str, str] = {}
        self.sent: list[dict[str, Any]] = []

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        path, method = request.url.path, request.method
        if path == "/mail/v1/send" and method == "POST":
            body = json.loads(request.content or b"{}")
            self.mail.append(body)
            return httpx.Response(201, json={"id": "mail_1", "status": "queued"})
        secret = re.fullmatch(r"/env/v1/secrets/([^/]+)/value", path)
        if secret and method == "GET":
            name = unquote(secret.group(1))
            if name not in self.secrets:
                return httpx.Response(404, json="not found")
            return httpx.Response(200, json={"value": self.secrets[name]})
        listed = re.fullmatch(r"/platform/v1/envs/([^/]+)/secrets(?:/([^/]+))?", path)
        if listed:
            name = unquote(listed.group(2)) if listed.group(2) else None
            if method == "PUT" and name:
                body = json.loads(request.content or b"{}")
                self.secrets[name] = body.get("value") or ""
                return httpx.Response(200, json={"name": name})
            if method == "GET" and name is None:
                return httpx.Response(200, json={"data": [{"name": key} for key in self.secrets]})
        if path == "/internal/v1/publish" and method == "POST":
            self.published.append(json.loads(request.content or b"{}"))
            return httpx.Response(200, json={"ok": True})
        if path.startswith("/storage/v1/"):
            return self._storage(request)
        if path == "/ai/v1/chat/completions" and method == "POST":
            body = json.loads(request.content or b"{}")
            self.sent.append(body)
            alias = body.get("model")
            if self.models.get(alias) == "embedding":
                return httpx.Response(400, json={"error": {"message": f"{alias!r} is a embedding model, not a chat model", "code": "wrong_kind"}})
            answer = self.mindr.get("chat") or {"id": "chat", "choices": [{"message": {"role": "assistant", "content": "ok"}}], "usage": {"total_tokens": 1}}
            if callable(answer):
                answer = answer(body)
            return httpx.Response(200, json=answer)
        if path == "/ai/v1/embeddings" and method == "POST":
            body = json.loads(request.content or b"{}")
            self.sent.append(body)
            answer = self.mindr.get("embed")
            if callable(answer):
                return httpx.Response(200, json=answer(body))
            texts = body.get("input") or []
            if isinstance(texts, str):
                texts = [texts]
            return httpx.Response(200, json={"data": [{"embedding": [0.1, 0.2], "index": i} for i, _ in enumerate(texts)], "usage": {}})
        agent = re.fullmatch(r"/agents/([^/]+)/runs", path)
        if agent and method == "POST":
            return httpx.Response(200, json={"id": "run_1", "status": "succeeded", "output": "done", "pending": []})
        knowledge = re.fullmatch(r"/ai/v1/knowledge/([^/]+)/(search|documents)", path)
        if knowledge and method == "POST":
            if knowledge.group(2) == "search":
                return httpx.Response(200, json={"data": []})
            return httpx.Response(200, json={"id": "doc_1", "status": "ready"})
        return None

    def _storage(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/storage/v1/sign/"):
            return httpx.Response(200, json={"url": "http://binx.test/signed"})
        key = path.split("/storage/v1/object/", 1)[-1]
        if request.method == "PUT":
            self.objects[key] = request.content
            return httpx.Response(200, json={"url": f"/storage/v1/object/{key}", "key": key.split("/", 1)[-1], "size": len(request.content)})
        if request.method == "GET":
            if key not in self.objects:
                return httpx.Response(404, json="not found")
            return httpx.Response(200, content=self.objects[key])
        if request.method == "DELETE":
            return httpx.Response(200 if self.objects.pop(key, None) is not None else 404, json={})
        return httpx.Response(404, json="not found")


class Instance:
    """One fake transport: kessi, then tablo, then the others."""

    def __init__(self, kessi: Kessi) -> None:
        self.kessi = kessi
        self.tablo = FakeTablo()
        self.others = FakeOthers()

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        registry = re.fullmatch(r"/platform/v1/envs(?:/[^/]+)?", request.url.path)
        if host in ("kessi.test", "kessi") or registry or request.url.path.startswith(("/internal/v1/keys", "/internal/v1/tokens", "/access/v1", "/.well-known", "/admin/v1")):
            answered = self.kessi.handle(request)
            if answered is not None:
                return answered
        found = self.tablo.handle(request)
        if found is not None:
            return found
        found = self.others.handle(request)
        if found is not None:
            return found
        if request.url.path.startswith("/platform/v1/envs"):
            return self.kessi.handle(request)
        return httpx.Response(404, json="not found")


@pytest.fixture
def database_url():
    if not ADMIN_URL:
        pytest.skip("no Postgres for hustl's tests")
    name = "hustl_test_" + uuid.uuid4().hex[:10]
    asyncio.run(_run(f'CREATE DATABASE "{name}"'))
    yield ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    asyncio.run(_run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def kessi() -> Kessi:
    return Kessi(list(ENVS))


@pytest.fixture
def instance(kessi) -> Instance:
    return Instance(kessi)


@pytest.fixture
def outbound(instance):
    return httpx.MockTransport(instance.handle)


@pytest.fixture
def settings(database_url, monkeypatch, tmp_path) -> Settings:
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    return Settings(
        database_url=database_url, generate_schemas=True, secret="test-secret", public_url="http://gateway.test",
        service_key=SECRET, worker_mode="inline", inline_worker=True, inline_scheduler=False, app_env="testing",
        code_path=str(tmp_path / "code"), remote_ttl=0, data_url="",
    )


@pytest.fixture
def hustl(settings, kessi, outbound, instance) -> Hustl:
    redis = fakeredis.FakeRedis(decode_responses=True)
    platform = Hustl(settings, kit=kessi.kit(redis=redis), redis=redis, transport=outbound)
    platform.services.data = MemoryData(resources=instance.tablo.resources, schemas=instance.tablo.schemas, records=instance.tablo.records)
    platform.instance = instance  # type: ignore[attr-defined]
    return platform


class ServiceError(Exception):
    """The old ServiceClient's error: the callee answered with an error status."""

    def __init__(self, status: int, body: Any) -> None:
        detail = body.get("detail") if isinstance(body, dict) else body
        super().__init__(f"hustl answered {status}: {detail}")
        self.status = status
        self.body = body


class HybridHttp:
    """Tablo's resource REST is answered by the fake; everything else goes to hustl."""

    def __init__(self, http: AsyncTestClient, instance: Instance) -> None:
        self.http = http
        self.instance = instance

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = kwargs.get("headers") or {}
        env = headers.get("x-environment") or "development"
        request = httpx.Request(method, "http://tablo.test" + path, headers={**headers, "x-environment": env}, content=json.dumps(kwargs["json"]).encode() if "json" in kwargs else kwargs.get("content"))
        found = self.instance.tablo.handle(request)
        if found is not None and path.startswith("/rest/v1/"):
            return found
        return await self.http.request(method, path, **kwargs)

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


class Studio:
    """Secret-key calls that answer the parsed body, or raise :class:`ServiceError`. Tablo's management paths go to the fake."""

    def __init__(self, http: AsyncTestClient, instance: Instance) -> None:
        self.http = http
        self.instance = instance

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        found = re.match(r"^/platform/v1/envs/([^/]+)", path)
        headers = {"apikey": SECRET, **({"x-environment": found.group(1)} if found else {}), **kwargs.pop("headers", {})}
        observe = re.search(r"/metrics|/requests", path)
        if observe:
            return await self._observe(method, path, kwargs)
        owned = re.search(r"/keys|/secrets", path) or path.rstrip("/").endswith(tuple(f"/envs/{env}" for env in ("development", "production", "staging")))
        if owned and not re.search(r"/resources|/schemas|/flows|/routes|/events|/jobs|/schedules|/webhooks|/inbound", path):
            env = found.group(1) if found else "development"
            body = kwargs.get("json")
            host = "kessi.test" if "/secrets" not in path else "nesto.test"
            request = httpx.Request(method, f"http://{host}" + path, headers={**headers, "x-environment": env}, content=json.dumps(body).encode() if body is not None else None)
            answered = self.instance.handle(request)
            parsed = answered.json() if answered.content else None
            if answered.status_code >= 400:
                raise ServiceError(answered.status_code, parsed)
            return parsed
        tablo = re.search(r"/resources|/schemas", path)
        if tablo:
            env = found.group(1) if found else "development"
            body = kwargs.get("json")
            request = httpx.Request(method, "http://tablo.test" + path, headers={**headers, "x-environment": env}, content=json.dumps(body).encode() if body is not None else None)
            answered = self.instance.tablo.handle(request)
            if answered is not None:
                parsed = answered.json() if answered.content else None
                if answered.status_code >= 400:
                    raise ServiceError(answered.status_code, parsed)
                return parsed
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

    async def _observe(self, method: str, path: str, kwargs: dict[str, Any]) -> Any:
        """Nesto's metrics and request inspector, built from hustl's own runs and the request stream."""
        from hustl.events.models import EventLog
        from hustl.flows.models import FlowRun
        from hustl.jobs.models import JobRun

        env_match = re.match(r"^/platform/v1/envs/([^/]+)", path)
        env = env_match.group(1) if env_match else "development"
        query = path.split("?", 1)[1] if "?" in path else ""
        params = {**{key: values[-1] for key, values in parse_qs(query).items()}, **(kwargs.get("params") or {})}
        path = path.split("?", 1)[0]
        if path.endswith("/metrics"):
            name = params.get("name")
            total = 0.0
            for event in self.api.platform.events.memory:
                payload = event.get("data") or event.get("payload") or {}
                if event.get("type") == "metric.incremented" or event.get("name") == "metric.incremented":
                    if name is None or payload.get("name") == name:
                        total += float(payload.get("value") or 0)
            rows = [{"name": name, "value": total}] if total else []
            return {"data": rows}
        request_id = params.get("request_id") or path.rsplit("/", 1)[-1]
        records = []
        if self.api.platform.redis is not None:
            for _id, fields in await self.api.platform.redis.xrange("pawabase:requests"):
                raw = fields.get("request") or fields.get(b"request")
                if isinstance(raw, bytes):
                    raw = raw.decode()
                record = json.loads(raw) if isinstance(raw, str) else raw
                if record and record.get("request_id") == request_id and (record.get("env") in (None, env)):
                    records.append(record)
        if path.rstrip("/").endswith("/requests"):
            return {"data": records}
        runs = [row for row in await FlowRun.filter(env=env, request_id=request_id)]
        events = [row for row in await EventLog.filter(env=env, request_id=request_id)]
        jobs = [row for row in await JobRun.filter(env=env, request_id=request_id)]
        logs = []
        for run in runs:
            for entry in run.logs or []:
                logs.append(entry)
        return {
            "request_id": request_id,
            "requests": records,
            "flow_runs": [{"flow": run.flow, "id": run.id} for run in runs],
            "events": [{"name": event.name} for event in events],
            "jobs": [{"id": job.id} for job in jobs],
            "logs": logs,
            "summary": {"logs": len(logs)},
        }


@dataclass
class Api:
    app: Any
    http: Any
    studio: Studio
    settings: Settings
    platform: Hustl
    kessi: Kessi
    instance: Instance
    extra: dict[str, Any] = field(default_factory=dict)

    async def auth_settings(self, env: str) -> dict[str, Any]:
        auth = json.loads(json.dumps(self.kessi.auth.get(env, {})))

        async def resolve(value: Any) -> Any:
            if isinstance(value, str) and value.startswith("secret://"):
                return self.instance.others.secrets.get(value.removeprefix("secret://"))
            if isinstance(value, dict):
                return {key: await resolve(item) for key, item in value.items()}
            if isinstance(value, list):
                return [await resolve(item) for item in value]
            return value

        return {"auth": await resolve(auth)}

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

    async def drain(self, timeout: float = 5.0) -> None:
        """Wait until the inline worker has emptied every queue."""
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            await self._flush_tablo_events()
            sizes = [await self.platform.queue.size(q) for q in PLATFORM_QUEUES]
            busy = await JobRun.filter(status__in=["queued", "active", "retrying"]).count()
            if not any(sizes) and not busy:
                return
            await asyncio.sleep(0.05)
        raise AssertionError("queues did not drain")

    async def _flush_tablo_events(self) -> None:
        pending, self.instance.tablo.events = self.instance.tablo.events, []
        for item in pending:
            await self.platform.emit_event(item["env"], item["name"], item["payload"])


@pytest.fixture
async def api(hustl, settings, kessi, instance):
    app = create_app(settings, hustl=hustl)
    await app._startup()
    http = AsyncTestClient(app, base_url="http://api.test")
    try:
        held = Api(app=app, http=HybridHttp(http, instance), studio=Studio(http, instance), settings=settings, platform=hustl, kessi=kessi, instance=instance)
        held.studio.api = held
        held.platform.auth_settings = held.auth_settings  # type: ignore[attr-defined]
        app.state["request_rollup"] = type("Rollup", (), {"flush": staticmethod(lambda: asyncio.sleep(0))})()
        yield held
    finally:
        await http.aclose()
        await app._shutdown()


async def reload_code(api: Api) -> None:
    from hustl.endpoints.mounted_code import forget_mounted_code, load_mounted_code

    forget_mounted_code()
    api.platform.code = load_mounted_code(api.settings.code_path)
    api.platform.forget("development")


@pytest.fixture
async def acme(api, settings, tmp_path):
    import textwrap

    code = tmp_path / "code"
    code.mkdir(parents=True, exist_ok=True)
    (code / "routes.py").write_text(
        textwrap.dedent(
            """
            from sillo import HttpContext, Router

            router = Router(prefix="/x/acme")

            @router.get("/hello")
            async def hello(ctx: HttpContext):
                return {"hello": "from normal Sillo code"}
            """
        )
    )
    await reload_code(api)
    return api
