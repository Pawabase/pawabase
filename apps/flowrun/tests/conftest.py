"""Flowrun's tests: a throwaway database in the instance's Postgres, a fake idhub, a fake Redis, and one fake transport for the other services."""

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
from gatekit.setup import GATHER_SECONDS
from gatekit.testing import SECRET, FakeIdhub
from gatekit.data import MemoryData
from sillo.testclient import AsyncTestClient

from flowrun.app import create_app
from flowrun.container import PLATFORM_QUEUES, Flowrun
from flowrun.jobs.models import JobRun
from flowrun.settings import Settings

os.environ.setdefault("SILLO_ENV_FILE", "")


def _admin_url() -> str | None:
    if url := os.environ.get("FLOWRUN_TEST_POSTGRES"):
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


class Idhub(FakeIdhub):
    """FakeIdhub that also answers the project's settings, keys and people."""

    def __init__(self) -> None:
        super().__init__()
        self.settings: dict[str, Any] = {}
        self.auth: dict[str, Any] = {}
        self.users: dict[str, dict[str, Any]] = {}
        self.issued: dict[str, dict[str, Any]] = {}
        self._next_key = 1

    def handle(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        if path == "/platform/v1/settings":
            if method == "PATCH":
                body = json.loads(request.content or b"{}")
                if "auth" in body:
                    self.auth = {**self.auth, **body["auth"]}
                if "settings" in body:
                    self.settings = {**self.settings, **body["settings"]}
            return httpx.Response(200, json={"project_name": "Shop", "settings": self.settings, "auth": self.auth})
        keys = re.fullmatch(r"/platform/v1/keys(?:/([^/]+)(/revoke)?)?", path)
        if keys:
            key_id, revoke = keys.group(1), keys.group(2)
            if method == "POST" and key_id is None:
                body = json.loads(request.content or b"{}")
                raw = f"pb_sk_test_{self._next_key}"
                self._next_key += 1
                row = {"id": f"k{self._next_key}", "key": raw, "name": body.get("name"), "role": "service" if body.get("role") == "secret" else body.get("role") or "anon", "scopes": body.get("scopes") or []}
                self.keys[raw] = {"role": row["role"], "key_id": row["id"], "scopes": row["scopes"]}
                self.issued[row["id"]] = row
                return httpx.Response(201, json=row)
            if method == "POST" and revoke:
                row = self.issued.get(key_id)
                if row is None:
                    return httpx.Response(404, json="not found")
                self.keys.pop(row["key"], None)
                return httpx.Response(200, json={"id": key_id, "revoked": True})
        user = re.fullmatch(r"/admin/v1/users/([^/]+)", path)
        if user:
            found_user = self.users.get(user.group(1))
            return httpx.Response(200, json=found_user) if found_user else httpx.Response(404, json="not found")
        return super().handle(request)


class FakeTablo:
    """In-memory tables, records, SQL and search, answering the calls flowrun makes to tablo."""

    def __init__(self) -> None:
        self.resources: dict[str, dict[str, Any]] = {}
        self.records: dict[str, dict[str, dict[str, Any]]] = {}
        self.schemas: dict[str, list[dict[str, Any]]] = {}
        self.next_id = 1
        self.events: list[dict[str, Any]] = []

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        method = request.method
        if path == "/rest/v1/manage/resources" and method == "GET":
            return httpx.Response(200, json={"data": list(self.resources.values())})
        if path == "/rest/v1/manage/resources" and method == "POST":
            body = json.loads(request.content or b"{}")
            body.setdefault("primary_key", "id")
            body.setdefault("events", True)
            self.resources[body["name"]] = body
            self.records.setdefault(body["name"], {})
            return httpx.Response(201, json=body)
        migrate = re.fullmatch(r"/rest/v1/manage/resources/([^/]+)/migrate", path)
        if migrate and method == "POST":
            return httpx.Response(200, json={"ok": True})
        if path == "/rest/v1/manage/schemas" and method == "GET":
            return httpx.Response(200, json={"data": [{"name": name, "fields": fields} for name, fields in self.schemas.items()]})
        records = re.fullmatch(r"/rest/v1/manage/resources/([^/]+)/records(?:/([^/]+))?", path)
        if records:
            resource, record_id = unquote(records.group(1)), records.group(2)
            return self._records(method, resource, record_id, request)
        rest = re.fullmatch(r"/rest/v1/([^/]+)(?:/([^/]+))?", path)
        if rest and rest.group(1) not in ("x",):
            resource, record_id = unquote(rest.group(1)), rest.group(2)
            if resource in self.resources:
                return self._records(method, resource, record_id, request)
        if path == "/internal/v1/sql" and method == "POST":
            return httpx.Response(200, json={"columns": [], "rows": [], "row_count": 0})
        if path == "/internal/v1/search" and method == "POST":
            return httpx.Response(200, json={"data": []})
        if path == "/internal/v1/transaction" and method == "POST":
            body = json.loads(request.content or b"{}")
            results = []
            for op in body.get("operations") or []:
                results.append(self._apply(op))
            return httpx.Response(200, json={"results": results})
        return None

    def _records(self, method: str, resource: str, record_id: str | None, request: httpx.Request) -> httpx.Response:
        store = self.records.setdefault(resource, {})
        key = (self.resources.get(resource) or {}).get("primary_key") or "id"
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
            self.events.append({"name": f"{resource}.created", "payload": {"resource": resource, "change": "created", "record": body, "events": True, "realtime": False}})
            return httpx.Response(201, json=body)
        if method in ("PATCH", "PUT") and record_id is not None:
            found = store.get(record_id)
            if found is None:
                return httpx.Response(404, json="no such record")
            found.update(json.loads(request.content or b"{}"))
            self.events.append({"name": f"{resource}.updated", "payload": {"resource": resource, "change": "updated", "record": found, "events": True, "realtime": False}})
            return httpx.Response(200, json=found)
        if method == "DELETE" and record_id is not None:
            found = store.pop(record_id, None)
            return httpx.Response(200, json=found or {}) if found else httpx.Response(404, json="no such record")
        return httpx.Response(404, json="not found")

    def _apply(self, op: dict[str, Any]) -> Any:
        kind, resource, record_id, data = op.get("op"), op.get("resource"), op.get("id"), op.get("data") or {}
        store = self.records.setdefault(resource, {})
        if kind == "create":
            return json.loads(self._records("POST", resource, None, httpx.Request("POST", "http://tablo.test", content=json.dumps(data))).content)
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
    """control, ai, storage_api and realtime."""

    def __init__(self) -> None:
        self.secrets: dict[str, str] = {}
        self.mail: list[dict[str, Any]] = []
        self.published: list[dict[str, Any]] = []
        self.objects: dict[str, bytes] = {}
        self.ai: dict[str, Any] = {}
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
        listed = re.fullmatch(r"/mail/v1/manage/secrets(?:/([^/]+))?", path)
        if listed:
            name = unquote(listed.group(1)) if listed.group(1) else None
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
            answer = self.ai.get("chat") or {"id": "chat", "choices": [{"message": {"role": "assistant", "content": "ok"}}], "usage": {"total_tokens": 1}}
            if callable(answer):
                answer = answer(body)
            return httpx.Response(200, json=answer)
        if path == "/ai/v1/embeddings" and method == "POST":
            body = json.loads(request.content or b"{}")
            self.sent.append(body)
            answer = self.ai.get("embed")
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
            return httpx.Response(200, json={"url": "http://storage_api.test/signed"})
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
    """One fake transport: idhub, then tablo, then the others."""

    def __init__(self, idhub: Idhub) -> None:
        self.idhub = idhub
        self.tablo = FakeTablo()
        self.others = FakeOthers()

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if host in ("idhub.test", "idhub") or request.url.path.startswith(("/platform/v1", "/internal/v1/keys", "/internal/v1/tokens", "/access/v1", "/.well-known", "/admin/v1")):
            answered = self.idhub.handle(request)
            if answered is not None:
                return answered
        found = self.tablo.handle(request)
        if found is not None:
            return found
        found = self.others.handle(request)
        if found is not None:
            return found
        return httpx.Response(404, json="not found")


@pytest.fixture
def database_url(tmp_path):
    if os.environ.get("PAWABASE_TEST_ENGINE") == "sqlite":
        yield f"sqlite://{tmp_path / 'sqlite'}"
        return
    if not ADMIN_URL:
        pytest.skip("no Postgres for flowrun's tests")
    name = "flowrun_test_" + uuid.uuid4().hex[:10]
    asyncio.run(_run(f'CREATE DATABASE "{name}"'))
    yield ADMIN_URL.rsplit("/", 1)[0] + "/" + name
    asyncio.run(_run(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def idhub() -> Idhub:
    return Idhub()


@pytest.fixture
def instance(idhub) -> Instance:
    return Instance(idhub)


@pytest.fixture
def outbound(instance):
    return httpx.MockTransport(instance.handle)


@pytest.fixture
def settings(database_url, monkeypatch, tmp_path) -> Settings:
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    return Settings(
        database_url=database_url, generate_schemas=True, secret="test-secret", public_url="http://gateway.test", mail_url="http://mail",
        service_key=SECRET, worker_mode="inline", inline_worker=True, inline_scheduler=False, app_env="testing",
        code_path=str(tmp_path / "code"), remote_ttl=0, data_url="", run_record_delay=0,
    )


@pytest.fixture
def flowrun(settings, idhub, outbound, instance) -> Flowrun:
    redis = fakeredis.FakeRedis(decode_responses=True)
    platform = Flowrun(settings, kit=idhub.kit(redis=redis), redis=redis, transport=outbound)
    platform.services.data = MemoryData(resources=instance.tablo.resources, schemas=instance.tablo.schemas, records=instance.tablo.records)
    platform.instance = instance  # type: ignore[attr-defined]
    return platform


class ServiceError(Exception):
    """The old ServiceClient's error: the callee answered with an error status."""

    def __init__(self, status: int, body: Any) -> None:
        detail = body.get("detail") if isinstance(body, dict) else body
        super().__init__(f"flowrun answered {status}: {detail}")
        self.status = status
        self.body = body


class HybridHttp:
    """Tablo's resource REST is answered by the fake; everything else goes to flowrun."""

    def __init__(self, http: AsyncTestClient, instance: Instance) -> None:
        self.http = http
        self.instance = instance

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = kwargs.get("headers") or {}
        request = httpx.Request(method, "http://tablo.test" + path, headers=headers, content=json.dumps(kwargs["json"]).encode() if "json" in kwargs else kwargs.get("content"))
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
        headers = {"apikey": SECRET, **kwargs.pop("headers", {})}
        path = re.sub(r"^/flows/v1/manage/(resources|schemas)", r"/rest/v1/manage/\1", path)
        path = re.sub(r"^/flows/v1/manage/secrets", "/mail/v1/manage/secrets", path)
        path = re.sub(r"^/flows/v1/manage/keys", "/platform/v1/keys", path)
        if re.search(r"/metrics|/requests", path) and path.startswith("/flows/v1/manage"):
            return await self._observe(method, path, kwargs)
        owned = path.startswith(("/platform/v1/keys", "/platform/v1/settings", "/mail/v1/manage/secrets"))
        if owned:
            body = kwargs.get("json")
            host = "idhub.test" if "/secrets" not in path else "control.test"
            request = httpx.Request(method, f"http://{host}" + path, headers=headers, content=json.dumps(body).encode() if body is not None else None)
            answered = self.instance.handle(request)
            parsed = answered.json() if answered.content else None
            if answered.status_code >= 400:
                raise ServiceError(answered.status_code, parsed)
            return parsed
        if path.startswith("/rest/v1/manage/"):
            body = kwargs.get("json")
            request = httpx.Request(method, "http://tablo.test" + path, headers=headers, content=json.dumps(body).encode() if body is not None else None)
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
        """Control's metrics and request inspector, built from flowrun's own runs and the request stream."""
        from flowrun.events.models import EventLog
        from flowrun.flows.models import FlowRun
        from flowrun.jobs.models import JobRun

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
            await asyncio.sleep(GATHER_SECONDS * 2)  # a request's record is sent this long after its answer
            for _id, fields in await self.api.platform.redis.xrange("pawabase:requests"):
                raw = fields.get("request") or fields.get(b"request")
                if isinstance(raw, bytes):
                    raw = raw.decode()
                record = json.loads(raw) if isinstance(raw, str) else raw
                if record and record.get("request_id") == request_id:
                    records.append(record)
        if path.rstrip("/").endswith("/requests"):
            return {"data": records}
        runs = [row for row in await FlowRun.filter(request_id=request_id)]
        events = [row for row in await EventLog.filter(request_id=request_id)]
        jobs = [row for row in await JobRun.filter(request_id=request_id)]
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
    platform: Flowrun
    idhub: Idhub
    instance: Instance
    extra: dict[str, Any] = field(default_factory=dict)

    async def auth_settings(self) -> dict[str, Any]:
        auth = json.loads(json.dumps(self.idhub.auth))

        async def resolve(value: Any) -> Any:
            if isinstance(value, str) and value.startswith("secret://"):
                return self.instance.others.secrets.get(value.removeprefix("secret://"))
            if isinstance(value, dict):
                return {key: await resolve(item) for key, item in value.items()}
            if isinstance(value, list):
                return [await resolve(item) for item in value]
            return value

        return {"auth": await resolve(auth)}

    def context_headers(self, role: str = "anon", scopes=()) -> dict[str, str]:
        key = f"pb_{'sk' if role == 'service' else 'pk'}_test_{len(scopes)}_{'_'.join(sorted(scopes)).replace(':', '-').replace('*', 'all')}"
        self.idhub.keys[key] = {"role": role, "key_id": "test", "scopes": list(scopes)}
        return {"apikey": key}

    def user_headers(self, user_id: str = "1", roles=(), perms=(), email=None) -> dict[str, str]:
        claims: dict[str, Any] = {"roles": list(roles), "perms": list(perms)}
        if email is not None:
            claims["email"] = email
        return self.idhub.headers(user_id, **claims)

    @property
    def events(self) -> list[dict[str, Any]]:
        return self.platform.events.memory

    async def drain(self, timeout: float = 5.0) -> None:
        """Wait until the inline worker has emptied every queue."""
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            await self._flush_tablo_events()
            await self.platform.flush_unconsumed()  # events nobody consumes reach the log in batches
            sizes = [await self.platform.queue.size(q) for q in PLATFORM_QUEUES]
            busy = await JobRun.filter(status__in=["queued", "active", "retrying"]).count()
            if not any(sizes) and not busy:
                return
            await asyncio.sleep(0.05)
        raise AssertionError("queues did not drain")

    async def _flush_tablo_events(self) -> None:
        pending, self.instance.tablo.events = self.instance.tablo.events, []
        for item in pending:
            await self.platform.emit_event(item["name"], item["payload"])


@pytest.fixture
async def api(flowrun, settings, idhub, instance):
    app = create_app(settings, flowrun=flowrun)
    await app._startup()
    http = AsyncTestClient(app, base_url="http://api.test")
    try:
        held = Api(app=app, http=HybridHttp(http, instance), studio=Studio(http, instance), settings=settings, platform=flowrun, idhub=idhub, instance=instance)
        held.studio.api = held
        held.platform.auth_settings = held.auth_settings  # type: ignore[attr-defined]
        app.state["request_rollup"] = type("Rollup", (), {"flush": staticmethod(lambda: asyncio.sleep(0))})()
        yield held
    finally:
        await http.aclose()
        await app._shutdown()


async def reload_code(api: Api) -> None:
    from flowrun.endpoints.mounted_code import forget_mounted_code, load_mounted_code

    forget_mounted_code()
    api.platform.code = load_mounted_code(api.settings.code_path)
    api.platform.forget()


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
