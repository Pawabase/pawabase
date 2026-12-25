"""Observe tests: the app on the test's own event loop, and stand-ins for the other services."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from gatekit.testing import PUBLISHABLE, SECRET
from sillo.testclient import AsyncTestClient
from tortoise.context import _current_context

from control.app import create_app
from control.observe import registry
from control.manage import owner


class ServiceError(Exception):
    def __init__(self, status, body, *, service=''):
        super().__init__(f'{service or "service"} answered {status}')
        self.status, self.body, self.service = status, body, service
from tests.fake_mail import FakeMail
from tests.paths import for_control

env = "development"


class World:
    """Rows the other services would hold."""

    def __init__(self) -> None:
        self.jobs: dict[str, list[dict[str, Any]]] = {}
        self.flow_runs: dict[str, list[dict[str, Any]]] = {}
        self.events: dict[str, list[dict[str, Any]]] = {}
        self.webhook_deliveries: dict[str, list[dict[str, Any]]] = {}
        self.webhooks: dict[str, list[dict[str, Any]]] = {}
        self.resources: dict[str, list[dict[str, Any]]] = {}
        self.records: dict[str, dict[str, list[dict[str, Any]]]] = {}
        self.keys: dict[str, list[dict[str, Any]]] = {}
        self.users: dict[str, list[dict[str, Any]]] = {}
        self.buckets: dict[str, list[dict[str, Any]]] = {}
        self.policies: dict[str, list[dict[str, Any]]] = {}
        self.workers: list[dict[str, Any]] = []
        self.mail = FakeMail()
        self.project: dict[str, Any] = {"project_name": "Pawabase", "settings": {}, "auth": {}}
        self.down: set[str] = set()
        self.broken: set[str] = set()
        self.storage_bytes: dict[str, int] = {}
        self.storage_driver = "s3"

    def rows(self, kind: str) -> list[dict[str, Any]]:
        return getattr(self, kind).setdefault(env, [])


WORLD = World()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _encode(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def _json(status: int, body: Any) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(body, default=_encode), headers={"content-type": "application/json"})


def _params(request: httpx.Request) -> dict[str, str]:
    return {key: values[-1] for key, values in parse_qs(urlparse(str(request.url)).query).items()}


_MANAGE = re.compile(r"^/(rest/v1|flows/v1|storage/v1|realtime/v1|ai/v1|agent|auth/v1)/manage(/.*)?$")


def _legacy(path: str) -> str:
    """A management path as this stand-in reads it: ``/flows/v1/manage/x`` is ``/platform/v1/envs/development/x``."""
    kept = re.match(r"^/platform/v1/(keys|key-scopes|policies)(/.*)?$", path)
    if kept:
        return f"/platform/v1/envs/development/{kept.group(1)}{kept.group(2) or ''}"
    found = _MANAGE.match(path)
    if found and (found.group(2) or "") == "/workers":
        return "/platform/v1/workers"
    if found:
        return ("/admin/v1/envs/development" if found.group(1) == "auth/v1" and (found.group(2) or "").startswith("/users") else "/platform/v1/envs/development") + (found.group(2) or "")
    return path


def _when(row: dict[str, Any]) -> datetime | None:
    stamp = row.get("created_at")
    if stamp is None:
        return None
    moment = stamp if isinstance(stamp, datetime) else datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _flow_stats(rows: list[dict[str, Any]], query: dict[str, str]) -> httpx.Response:
    """What flowrun's ``/flow-stats`` answers: runs per step since a time, the busiest flows and latest failures from another."""
    since = datetime.fromisoformat(query["since"])
    start = datetime.fromisoformat(query["start"])
    step = int(query["step_seconds"])
    buckets: dict[int, list[int]] = {}
    flows: dict[str, int] = {}
    failures = []
    for row in sorted(rows, key=lambda r: _when(r) or since, reverse=True):
        moment = _when(row) or since
        if moment < since:
            continue
        bucket = buckets.setdefault(int(moment.timestamp() // step * step), [0, 0])
        bucket[0] += 1
        bucket[1] += row.get("status") == "failed"
        if moment >= start:
            flows[row.get("flow")] = flows.get(row.get("flow"), 0) + 1
            if row.get("status") == "failed" and len(failures) < 5:
                failures.append({"id": row.get("id"), "flow": row.get("flow"), "error": (row.get("error") or "")[:200], "at": moment.isoformat()})
    return _json(200, {
        "buckets": [{"t": t, "runs": v[0], "failed": v[1]} for t, v in sorted(buckets.items())],
        "top_flows": [{"name": f, "count": n} for f, n in sorted(flows.items(), key=lambda item: (-item[1], item[0]))[:6]],
        "failures": failures,
    })


def handle(request: httpx.Request) -> httpx.Response:
    path = _legacy(request.url.path)
    env = request.headers.get("x-environment") or "development"
    host = (request.url.host or "").split(":")[0]
    service = {"idhub": "idhub", "tablo": "tablo", "storage_api": "storage_api", "realtime": "realtime", "flowrun": "flowrun", "ai": "ai", "mail": "mail", "backups": "backups"}.get(host, owner(path))
    if service in WORLD.down:
        return httpx.Response(503, json={"detail": f"{service} is down"})
    if service == "mail":
        return WORLD.mail.handle(request)
    method = request.method
    body = json.loads(request.content) if request.content else {}
    query = _params(request)

    if path == "/internal/v1/storage/usage":
        return _json(200, {"driver": WORLD.storage_driver, "bytes": WORLD.storage_bytes.get(env, 0), "truncated": False})
    if path == "/internal/v1/sql":
        target = body.get("env") or env
        if target in WORLD.broken:
            return httpx.Response(503, json={"detail": "database is down"})
        return _json(200, {"columns": ["pg_database_size"], "rows": [[4096]], "row_count": 1})
    if path.startswith("/internal/v1/cache"):
        return _json(200, {"backend": "none", "stats": {}, "invalidated": 0})
    if path == "/platform/v1/settings":
        if method == "PATCH":
            WORLD.project["settings"].update(body.get("settings") or {})
        return _json(200, WORLD.project)
    if path == "/platform/v1/workers":
        return _json(200, {"data": WORLD.workers})
    if path == "/platform/v1/envs" and method == "GET":
        return _json(200, {"data": [{"name": "development", "is_default": True, "settings": {}}, {"name": "production", "is_default": False, "settings": {}}]})
    if path == "/platform/v1/envs" and method == "POST":
        return _json(201, body)

    parts = [p for p in path.split("/") if p]
    if parts[:3] == ["platform", "v1", "envs"] and len(parts) >= 4:
        env = parts[3]
        rest = parts[4:]
        kind = rest[0] if rest else ""
        name = rest[1] if len(rest) > 1 else None
        if kind == "flow-stats":
            return _flow_stats(WORLD.flow_runs.get(env, []), query)
        if kind in ("jobs", "flow-runs", "events", "webhook-deliveries", "webhooks", "schedules", "failed-jobs", "queues"):
            store = {
                "jobs": WORLD.jobs, "failed-jobs": WORLD.jobs, "flow-runs": WORLD.flow_runs, "events": WORLD.events,
                "webhook-deliveries": WORLD.webhook_deliveries, "webhooks": WORLD.webhooks, "schedules": {}, "queues": {},
            }[kind]
            rows = list(store.get(env, []) if isinstance(store, dict) else [])
            if kind == "failed-jobs":
                rows = [row for row in rows if row.get("status") == "failed"]
            if query.get("status"):
                wanted = query["status"]
                rows = [row for row in rows if row.get("status") == wanted or (wanted == "succeeded" and row.get("status") == "completed")]
            if query.get("request_id"):
                rows = [row for row in rows if row.get("request_id") == query["request_id"]]
            if query.get("job_id"):
                rows = [row for row in rows if row.get("job_id") == query["job_id"]]
            if query.get("since"):
                floor = datetime.fromisoformat(query["since"].replace("Z", "+00:00"))
                rows = [row for row in rows if _when(row) is None or _when(row) >= floor]
            if query.get("count") == "1":
                return _json(200, {"total": len(rows)})
            if name:
                found = next((row for row in rows if str(row.get("id")) == name or row.get("name") == name), None)
                return _json(200, found) if found else _json(404, {"detail": "not found"})
            return _json(200, {"data": rows, "total": len(rows)})
        if kind == "resources":
            rows = WORLD.resources.setdefault(env, [])
            if method == "POST" and name is None:
                rows.append(body)
                return _json(201, body)
            if name and rest[2:] == ["migrate"]:
                return _json(200, {"table": name})
            if name and rest[2:] == ["schema"]:
                return _json(200, {"data": []})
            if name and rest[2:] == ["import"] and method == "POST":
                held = WORLD.records.setdefault(env, {}).setdefault(name, [])
                for item in body.get("rows") or []:
                    held.append({"id": str(len(held) + 1), **item})
                return _json(200, {"imported": len(body.get("rows") or [])})
            if name and rest[2:3] == ["records"]:
                held = WORLD.records.setdefault(env, {}).setdefault(name, [])
                if method == "GET" and len(rest) == 3:
                    q = (query.get("q") or "").lower()
                    data = [row for row in held if not q or q in str(row).lower()]
                    for key, value in query.items():
                        if key.startswith("filter[") and key.endswith("]"):
                            column, _, spec = key[7:-1], "", value
                            op, _, wanted = spec.partition(".")
                            if op == "gte":
                                data = [row for row in data if float(row.get(column) or 0) >= float(wanted)]
                    return _json(200, {"data": data, "total": len(data)})
                if method == "POST" and rest[3:] == []:
                    row = {"id": str(len(held) + 1), **(body.get("data") or body)}
                    held.append(row)
                    return _json(201, row)
                if method == "POST" and rest[3:] == ["import"]:
                    for item in body.get("rows") or []:
                        held.append({"id": str(len(held) + 1), **item})
                    return _json(200, {"imported": len(body.get("rows") or [])})
                rec = rest[3] if len(rest) > 3 else None
                found = next((row for row in held if str(row.get("id")) == rec), None)
                if method == "PATCH" and found:
                    found.update(body.get("data") or body)
                    return _json(200, found)
                if method == "DELETE" and found:
                    held.remove(found)
                    return _json(200, found)
                return _json(404, {"detail": "no such record"})
            if name:
                found = next((row for row in rows if row.get("name") == name), None)
                if method == "DELETE" and found:
                    rows.remove(found)
                    return _json(204, {})
                return _json(200, found) if found else _json(404, {"detail": "no such resource"})
            return _json(200, {"data": rows, "total": len(rows)})
        if kind == "keys":
            rows = WORLD.keys.setdefault(env, [])
            if method == "POST" and name is None:
                row = {"id": f"k{len(rows)+1}", "key": f"pb_sk_{len(rows)+1}" if body.get("role") == "secret" else f"pb_pk_{len(rows)+1}", **body}
                rows.append(row)
                return _json(201, row)
            return _json(200, {"data": rows, "total": len(rows)})
        if kind == "buckets":
            rows = WORLD.buckets.setdefault(env, [])
            if method == "POST" and name is None:
                rows.append(body)
                return _json(201, body)
            if name and rest[2:] == ["objects"]:
                return _json(200, {"files": [], "data": []})
            if name and "shares" in rest:
                return _json(404, {"detail": "no such object"})
            return _json(200, {"data": rows, "total": len(rows)})
        if kind == "policies":
            rows = WORLD.policies.setdefault(env, [])
            if method == "POST":
                rows.append(body)
                return _json(201, body)
            if name and method == "DELETE":
                WORLD.policies[env] = [row for row in rows if row.get("name") != name]
                return _json(204, {})
            return _json(200, {"data": rows, "total": len(rows)})
        if kind == "schema" and rest[1:] == ["drift"]:
            return _json(200, {"pending": [], "missing": [], "external": [], "review": []})
        if kind in ("schemas", "routes", "flows", "subscriptions", "schedules", "inbound-hooks", "openapi"):
            if kind == "openapi":
                return _json(200, {"openapi": "3.0.0", "paths": {}})
            return _json(200, {"data": [], "total": 0})
        if kind == "database":
            if rest[1:] == []:
                return _json(200, {"tables": []})
            if len(rest) >= 3 and rest[1] == "tables":
                held = WORLD.records.get(env, {}).get(rest[2], [])
                return _json(200, {"table": rest[2], "rows": len(held)})
            if rest[1:] == ["query"] or "sql" in path:
                sql = str(body.get("sql") or "")
                if sql.strip().upper().startswith("DELETE") and not body.get("allow_write"):
                    return _json(422, {"detail": "allow_write is required"})
                if sql.strip().upper().startswith("DELETE") and body.get("allow_write"):
                    return _json(422, {"detail": "confirm with 'write'"})
                held = next(iter(WORLD.records.get(env, {}).values()), [])
                titles = sorted(str(row.get("title") or "") for row in held) or ["a", "b", "c"]
                return _json(200, {"columns": ["title"], "rows": [[title] for title in titles]})
        if kind == "auth" and rest[1:] == ["roles"]:
            return _json(200, {"data": []})
        if kind == "auth" and rest[1:] == ["users"]:
            return _json(200, {"data": WORLD.users.get(env, []), "total": len(WORLD.users.get(env, []))})
        if kind == "ai":
            return _json(200, {"data": [], "total": 0})
        if kind in ("agents", "agent-runs", "knowledge-bases", "snapshots", "database"):
            if kind == "snapshots" and method == "POST":
                return _json(201, body)
            return _json(200, {"data": [], "total": 0, "health": {}})
        if kind == "overview":
            return _json(200, {"env": env})
        return _json(200, {"data": [], "total": 0})

    if path.startswith("/admin/v1/"):
        return _json(200, {"data": WORLD.users.get(env, []), "total": len(WORLD.users.get(env, []))})
    if path.startswith("/platform/v1/"):
        return _json(200, {"data": [], "total": 0})
    if path.startswith("/storage/v1"):
        return _json(200, {"files": [], "data": []})
    return _json(404, {"detail": "not found"})


class _Store:
    def __init__(self, kind: str) -> None:
        self.kind = kind

    async def create(self, **fields: Any) -> SimpleNamespace:
        fields.setdefault("created_at", datetime.now(UTC))
        fields.setdefault("updated_at", datetime.now(UTC))
        WORLD.rows(self.kind).append(fields)
        return SimpleNamespace(**fields)

    def filter(self, **fields: Any) -> _Query:
        return _Query(self.kind, fields)


class _Query:
    def __init__(self, kind: str, fields: dict[str, Any]) -> None:
        self.kind, self.fields = kind, fields

    def _match(self) -> list[dict[str, Any]]:
        found = []
        for env, rows in getattr(WORLD, self.kind).items():
            for row in rows:
                if all(row.get(key) == value for key, value in self.fields.items()):
                    found.append(row)
        return found

    async def delete(self) -> int:
        gone = 0
        for env, rows in list(getattr(WORLD, self.kind).items()):
            keep = [row for row in rows if not all(row.get(key) == value for key, value in self.fields.items())]
            gone += len(rows) - len(keep)
            getattr(WORLD, self.kind)[env] = keep
        return gone


JobRun = _Store("jobs")
FlowRun = _Store("flow_runs")
EventLog = _Store("events")
WebhookDelivery = _Store("webhook_deliveries")
WebhookEndpoint = _Store("webhooks")


async def remember(api: Any, records: list[dict[str, Any]]) -> None:
    """Put request records on the stream and take them in, as the services and control's reader do."""
    ingest = api.control.observe.requests
    for record in records:
        await api.control.redis.xadd("pawabase:requests", {"request": json.dumps(record, default=str)})
    await ingest.drain()


async def plan(api: Any, **limits: Any) -> None:
    """Write a project's plan limits into the registry, as idhub would."""
    WORLD.project["settings"]["project_limits"] = limits
    registry.forget(api.control)


class Reply:
    def __init__(self, status_code: int, content: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.status_code = status_code
        self.content = content
        self.headers = headers or {}
        self.text = content.decode("utf-8", "replace")

    def json(self) -> Any:
        return json.loads(self.content) if self.content else None


class Http:
    def __init__(self, inner: AsyncTestClient, default_headers: dict[str, str] | None = None) -> None:
        self.inner, self.default_headers = inner, default_headers or {}

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = {**self.default_headers, **kwargs.pop("headers", {})}
        path = for_control(path)
        target = urlparse(path).path
        if owner(target) != "control" and (target.startswith("/platform/v1") or target.startswith("/admin/v1") or target.startswith("/rest") or target.startswith("/storage")):
            request = httpx.Request(method, "http://elsewhere" + path, headers=headers, json=kwargs.get("json"), content=kwargs.get("content"), params=kwargs.get("params"))
            answer = handle(request)
            return Reply(answer.status_code, answer.content, dict(answer.headers))
        return await self.inner.request(method, path, headers=headers, **kwargs)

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
    def __init__(self, http: Http, headers: dict[str, str]) -> None:
        self.http, self._headers = http, headers

    def headers(self) -> dict[str, str]:
        return dict(self._headers)

    async def call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self.http.request(method, path, headers={**self._headers, **kwargs.pop("headers", {})}, **kwargs)
        try:
            body = response.json() if response.content else None
        except ValueError:
            body = response.text
        if response.status_code >= 400:
            raise ServiceError(response.status_code, body)
        return body

    async def get(self, path: str, **kwargs: Any) -> Any:
        return await self.call("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> Any:
        return await self.call("POST", path, **kwargs)

    async def put(self, path: str, **kwargs: Any) -> Any:
        return await self.call("PUT", path, **kwargs)

    async def patch(self, path: str, **kwargs: Any) -> Any:
        return await self.call("PATCH", path, **kwargs)

    async def delete(self, path: str, **kwargs: Any) -> Any:
        return await self.call("DELETE", path, **kwargs)

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        kwargs.pop("on_behalf_of", None)
        kwargs.pop("context", None)
        return await self.call(method, path, **kwargs)


class Api:
    def __init__(self, control: Any, idhub: Any, http: Http, inner: AsyncTestClient) -> None:
        self.control, self.idhub, self.http, self.inner = control, idhub, http, inner
        self.app = None
        self.settings = control.settings
        self.platform = control
        self.studio = Studio(http, idhub.headers(secret=True))
        self.world = WORLD

    def context_headers(self, role: str = "anon", scopes=()) -> dict[str, str]:
        key = SECRET if role == "service" else PUBLISHABLE
        held = dict(self.idhub.keys.get(key) or {})
        if scopes:
            held["scopes"] = list(scopes)
        if role == "service":
            held["role"] = "service"
        self.idhub.keys[key] = held
        answers = getattr(self.control.kit, "_answers", None)
        if answers is not None:
            answers.clear()
        return self.idhub.headers(secret=(role == "service"))

    def user_headers(self, user_id: str = "1", **claims: Any) -> dict[str, str]:
        return self.idhub.headers(user=user_id, **claims)

    async def drain(self, timeout: float = 5.0) -> None:
        await self.control.observe.fresh()


@pytest.fixture
def outbound():
    WORLD.__init__()
    return httpx.MockTransport(handle)


@pytest.fixture
async def api(control, idhub):
    await control.redis.hset(
        "pawabase:environments",
        mapping={
            "development": json.dumps({"default": True, "settings": {}}),
            "production": json.dumps({"default": False, "settings": {}}),
        },
    )
    app = create_app(control.settings, control=control)
    async with AsyncTestClient(app) as inner:
        token = _current_context.set(control.db._root_context)
        try:
            held = Api(control, idhub, Http(inner, idhub.headers(secret=True)), inner)
            held.app = app
            yield held
        finally:
            _current_context.reset(token)
