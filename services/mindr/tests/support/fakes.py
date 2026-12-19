"""Stand-ins for the other services of the instance, so mindr's tests can keep the old assertions that read tables, flows and secrets."""

from __future__ import annotations

import json
import re
import uuid
from typing import Any

import httpx


def _json(request: httpx.Request) -> Any:
    if not request.content:
        return {}
    try:
        return json.loads(request.content)
    except ValueError:
        return {}


class FakeInstance:
    """Answers tablo, hustl, nesto, binx, pingr and kessi's registry from memory."""

    def __init__(self, kessi: Any) -> None:
        self.kessi = kessi
        self.resources: dict[str, dict[str, dict[str, Any]]] = {}
        self.records: dict[str, dict[str, list[dict[str, Any]]]] = {}
        self.schemas: dict[str, dict[str, Any]] = {}
        self.flows: dict[str, dict[str, dict[str, Any]]] = {}
        self.routes: dict[str, dict[str, dict[str, Any]]] = {}
        self.secrets: dict[str, dict[str, str]] = {}
        self.events: dict[str, list[dict[str, Any]]] = {}
        self.buckets: dict[str, dict[str, dict[str, Any]]] = {}
        self.objects: dict[str, dict[str, dict[str, bytes]]] = {}
        self.mindr: Any = None
        self.http: Any = None

    def env_of(self, request: httpx.Request) -> str:
        return request.headers.get("x-environment") or "development"

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        env = self.env_of(request)
        if path.startswith("/platform/v1/envs/") and path.count("/") == 4:
            return self.kessi.handle(request)
        if path == "/platform/v1/envs" and request.method == "POST":
            body = _json(request)
            name = body.get("name")
            if name and name not in self.kessi.envs:
                self.kessi.envs.append(name)
                self.kessi.settings[name] = {}
                self.kessi.policies[name] = {}
            return httpx.Response(201, json={"name": name})
        if path == "/platform/v1/blocks":
            return httpx.Response(200, json={"data": []})
        if path.startswith("/internal/v1/search"):
            return self._search(env, _json(request))
        if path.startswith("/internal/v1/sql"):
            return httpx.Response(200, json={"columns": [], "rows": [], "row_count": 0})
        if path.startswith("/env/v1/secrets/"):
            return self._secret_value(env, path)
        if path.startswith("/storage/v1/"):
            return self._storage(request, env, path)
        if path.startswith("/flows/v1/"):
            return await self._run_flow(env, path.rsplit("/", 1)[-1], _json(request), data_plane=True)
        if path.startswith("/rest/"):
            return self._rest(request, env, path)
        managed = re.fullmatch(r"/platform/v1/envs/([^/]+)(/.*)?", path)
        if managed:
            return await self._manage(request, managed.group(1), managed.group(2) or "/", _json(request))
        if path.startswith("/mail/"):
            return httpx.Response(201, json={"id": "m1", "status": "queued"})
        return httpx.Response(404, json={"detail": "not found"})

    def _bucket(self, store: dict, env: str) -> dict:
        return store.setdefault(env, {})

    async def _manage(self, request: httpx.Request, env: str, rest: str, body: Any) -> httpx.Response:
        method = request.method
        parts = [p for p in rest.split("/") if p]
        if not parts:
            return httpx.Response(404, json={"detail": "not found"})
        kind = parts[0]
        if kind == "resources":
            return self._resources(method, env, parts[1:], body, request)
        if kind == "schemas":
            return self._list_or_crud(self._bucket(self.schemas, env), method, parts[1:], body, key="name")
        if kind == "flows":
            if len(parts) == 3 and parts[2] == "run" and method == "POST":
                return await self._run_flow(env, parts[1], body, data_plane=False)
            return self._list_or_crud(self._bucket(self.flows, env), method, parts[1:], body, key="name")
        if kind == "routes":
            return self._routes(method, env, parts[1:], body)
        if kind == "secrets":
            return self._secrets(method, env, parts[1:], body)
        if kind == "events":
            rows = []
            if self.mindr is not None:
                for event in self.mindr.events.memory:
                    if event.get("env") == env:
                        rows.append({**event, "name": event.get("type") or event.get("name")})
            rows.extend(self.events.get(env, []))
            name = request.url.params.get("name")
            if name:
                rows = [e for e in rows if e.get("name") == name]
            return httpx.Response(200, json={"data": rows})
        if kind == "buckets":
            store = self._bucket(self.buckets, env)
            if method == "GET" and len(parts) == 1:
                return httpx.Response(200, json={"data": list(store.values())})
            return self._list_or_crud(store, method, parts[1:], body, key="name")
        if kind in ("logs", "requests", "issues", "observability", "jobs", "failed-jobs", "flow-runs", "policies",
                    "mail-templates", "schedules", "subscriptions", "webhooks"):
            if method == "GET" and len(parts) == 1:
                return httpx.Response(200, json={"data": []})
            return httpx.Response(200, json={"data": []})
        if kind == "database" and len(parts) > 1 and parts[1] == "query":
            return httpx.Response(200, json={"columns": [], "rows": [], "row_count": 0})
        return httpx.Response(404, json={"detail": "not found"})

    def _list_or_crud(self, store: dict, method: str, rest: list[str], body: Any, *, key: str) -> httpx.Response:
        if method == "GET" and not rest:
            return httpx.Response(200, json={"data": list(store.values())})
        if method == "POST" and not rest:
            name = body.get(key) or body.get("name")
            if name in store:
                return httpx.Response(409, json={"detail": "already exists"})
            store[name] = dict(body)
            return httpx.Response(201, json=store[name])
        if not rest:
            return httpx.Response(404, json={"detail": "not found"})
        name = rest[0]
        if method == "GET":
            if name not in store:
                return httpx.Response(404, json={"detail": "not found"})
            return httpx.Response(200, json=store[name])
        if method == "PUT":
            if name not in store:
                return httpx.Response(404, json={"detail": "not found"})
            store[name] = {**(body or {}), key: name}
            return httpx.Response(200, json=store[name])
        if method == "PATCH":
            if name not in store:
                return httpx.Response(404, json={"detail": "not found"})
            store[name] = {**store[name], **(body or {})}
            return httpx.Response(200, json=store[name])
        if method == "DELETE":
            store.pop(name, None)
            return httpx.Response(204)
        return httpx.Response(404, json={"detail": "not found"})

    def _resources(self, method: str, env: str, rest: list[str], body: Any, request: httpx.Request) -> httpx.Response:
        store = self._bucket(self.resources, env)
        rows = self.records.setdefault(env, {})
        if method == "GET" and not rest:
            return httpx.Response(200, json={"data": list(store.values())})
        if method == "POST" and not rest:
            name = body["name"]
            if name in store:
                return httpx.Response(409, json={"detail": "resource already exists"})
            bad = next((f.get("name") for f in body.get("fields") or [] if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", str(f.get("name") or ""))), None)
            if bad:
                return httpx.Response(422, json={"detail": f"fields: {bad!r} is not a valid field name"})
            item = {"primary_key": "id", "id_type": "ulid", "timestamps": True, "tags": [], **body}
            store[name] = item
            rows.setdefault(name, [])
            return httpx.Response(201, json=item)
        if not rest:
            return httpx.Response(404, json={"detail": "not found"})
        name = rest[0]
        if name not in store and not (len(rest) > 1 and rest[1] in ("migrate", "schema", "records")):
            if method == "GET":
                return httpx.Response(404, json={"detail": f"no resource {name!r}"})
        if len(rest) == 1:
            if method == "GET":
                if name not in store:
                    return httpx.Response(404, json={"detail": f"no resource {name!r}"})
                return httpx.Response(200, json=store[name])
            if method == "PUT":
                store[name] = {**(body or {}), "name": name}
                return httpx.Response(200, json=store[name])
            if method == "PATCH":
                store[name] = {**store.get(name, {}), **body, "name": name}
                return httpx.Response(200, json=store[name])
            if method == "DELETE":
                store.pop(name, None)
                rows.pop(name, None)
                return httpx.Response(204)
        if rest[1] == "migrate" and method == "POST":
            return httpx.Response(200, json={"migration": None})
        if rest[1] == "schema" and method == "GET":
            return httpx.Response(200, json={"exists": name in store, "state": "in_sync" if name in store else "missing"})
        if rest[1] == "records":
            return self._records(method, env, name, rest[2:], body, request)
        return httpx.Response(404, json={"detail": "not found"})

    def _records(self, method: str, env: str, name: str, rest: list[str], body: Any, request: httpx.Request) -> httpx.Response:
        rows = self.records.setdefault(env, {}).setdefault(name, [])
        if method == "GET" and not rest:
            return httpx.Response(200, json={"data": list(rows), "total": len(rows)})
        if method == "POST" and not rest:
            row = {"id": uuid.uuid4().hex[:26].upper(), **(body or {})}
            rows.append(row)
            return httpx.Response(201, json=row)
        if rest:
            found = next((r for r in rows if str(r.get("id")) == rest[0]), None)
            if found is None:
                return httpx.Response(404, json={"detail": "not found"})
            if method == "GET":
                return httpx.Response(200, json=found)
            if method in ("PATCH", "PUT"):
                found.update(body or {})
                return httpx.Response(200, json=found)
            if method == "DELETE":
                rows.remove(found)
                return httpx.Response(204)
        return httpx.Response(404, json={"detail": "not found"})

    def _rest(self, request: httpx.Request, env: str, path: str) -> httpx.Response:
        parts = [p for p in path.split("/") if p]
        # /rest/v1/{resource}[/{id}]
        if len(parts) < 3:
            return httpx.Response(404, json={"detail": "not found"})
        name = parts[2]
        store = self.resources.get(env, {})
        if name not in store:
            return httpx.Response(404, json={"detail": f"no resource {name!r}"})
        rows = self.records.setdefault(env, {}).setdefault(name, [])
        params = dict(request.url.params)
        if request.method == "GET" and len(parts) == 3:
            data = list(rows)
            for key, value in params.items():
                if key.startswith("filter[") and key.endswith("]"):
                    field = key[7:-1]
                    if value == "is.null":
                        data = [r for r in data if r.get(field) is None]
                    elif value.startswith("eq."):
                        data = [r for r in data if str(r.get(field)) == value[3:]]
            return httpx.Response(200, json={"data": data, "total": len(data)})
        if request.method == "POST" and len(parts) == 3:
            row = {"id": uuid.uuid4().hex[:26].upper(), **_json(request)}
            rows.append(row)
            return httpx.Response(201, json=row)
        if len(parts) == 4:
            found = next((r for r in rows if str(r.get("id")) == parts[3]), None)
            if found is None:
                return httpx.Response(404, json={"detail": f"no {name} record {parts[3]!r}"})
            if request.method == "GET":
                return httpx.Response(200, json=found)
            if request.method in ("PATCH", "PUT"):
                found.update(_json(request))
                return httpx.Response(200, json=found)
            if request.method == "DELETE":
                rows.remove(found)
                return httpx.Response(204)
        return httpx.Response(404, json={"detail": "not found"})

    def _routes(self, method: str, env: str, rest: list[str], body: Any) -> httpx.Response:
        store = self._bucket(self.routes, env)
        if method == "GET" and not rest:
            return httpx.Response(200, json={"data": list(store.values())})
        if method == "POST" and not rest:
            item = {
                "id": uuid.uuid4().hex[:26].upper(), "description": "", "policy": None, "input_fields": None,
                "input_schema": None, "response_schema": None, "transformer": None, "handler_type": "flow",
                "rate_limit": {}, "cache_ttl": 0, "tags": [], "enabled": True, **body,
            }
            store[item.get("name") or item["id"]] = item
            return httpx.Response(201, json=item)
        if rest:
            name = rest[0]
            found = store.get(name) or next((r for r in store.values() if r.get("id") == name or r.get("name") == name), None)
            if found is None:
                return httpx.Response(404, json={"detail": "not found"})
            if method == "GET":
                return httpx.Response(200, json=found)
            if method == "PUT":
                kept = found.get("id")
                found.clear()
                found.update({
                    "description": "", "policy": None, "input_fields": None, "input_schema": None,
                    "response_schema": None, "transformer": None, "handler_type": "flow",
                    "rate_limit": {}, "cache_ttl": 0, "tags": [], "enabled": True, **(body or {}),
                })
                if kept:
                    found["id"] = kept
                return httpx.Response(200, json=found)
            if method == "PATCH":
                found.update(body or {})
                return httpx.Response(200, json=found)
            if method == "DELETE":
                store.pop(found.get("name") or name, None)
                return httpx.Response(204)
        return httpx.Response(404, json={"detail": "not found"})

    def _secrets(self, method: str, env: str, rest: list[str], body: Any) -> httpx.Response:
        store = self.secrets.setdefault(env, {})
        if method == "GET" and not rest:
            return httpx.Response(200, json={"data": [{"name": n} for n in store]})
        if rest:
            name = rest[0]
            if method in ("PUT", "POST"):
                store[name] = (body or {}).get("value", "")
                return httpx.Response(200, json={"name": name})
            if method == "GET":
                if name not in store:
                    return httpx.Response(404, json={"detail": "not found"})
                return httpx.Response(200, json={"name": name, "value": store[name]})
        return httpx.Response(404, json={"detail": "not found"})

    def _secret_value(self, env: str, path: str) -> httpx.Response:
        name = path.rsplit("/", 2)[-2] if path.endswith("/value") else path.rsplit("/", 1)[-1]
        store = self.secrets.get(env, {})
        if name not in store:
            return httpx.Response(404, json={"detail": "not found"})
        return httpx.Response(200, json={"value": store[name]})

    def _storage(self, request: httpx.Request, env: str, path: str) -> httpx.Response:
        if path.endswith("/ensure"):
            body = _json(request)
            name = body.get("name") or "agent-images"
            self._bucket(self.buckets, env)[name] = {"name": name, **body}
            return httpx.Response(200, json={"name": name})
        parts = [p for p in path.split("/") if p]
        # PUT/GET /storage/v1/object/{bucket}/{key}
        if len(parts) >= 5 and parts[2] == "object" and parts[3] != "public":
            bucket, key = parts[3], "/".join(parts[4:])
            store = self.objects.setdefault(env, {}).setdefault(bucket, {})
            if request.method == "PUT":
                store[key] = request.content or b""
                url = f"http://gateway.test/storage/v1/files/{env}/{bucket}/{key}"
                return httpx.Response(200, json={"url": url, "key": key})
            if request.method == "GET":
                data = store.get(key)
                if data is None:
                    return httpx.Response(404, json={"detail": "not found"})
                return httpx.Response(200, content=data)
        if len(parts) >= 6 and parts[2] == "object" and parts[3] == "public":
            env_name, bucket, key = parts[4], parts[5], "/".join(parts[6:])
            data = self.objects.get(env_name, {}).get(bucket, {}).get(key)
            if data is None:
                return httpx.Response(404, json={"detail": "not found"})
            return httpx.Response(200, content=data)
        return httpx.Response(200, json={"url": f"http://files.test{path}"})

    def _search(self, env: str, body: Any) -> httpx.Response:
        return httpx.Response(200, json={"data": []})

    async def _mindr(self, method: str, path: str, env: str, **kwargs: Any) -> Any:
        headers = {"apikey": "pb_sk_test_secret", "x-environment": env, **kwargs.pop("headers", {})}
        response = await self.http.request(method, path, headers=headers, **kwargs)
        try:
            body = response.json()
        except ValueError:
            body = response.text
        if response.status_code >= 400:
            return {"error": body, "status": response.status_code}
        return body

    def _fill(self, text: str, incoming: Any) -> str:
        payload = incoming if isinstance(incoming, dict) else {}

        def repl(found: re.Match[str]) -> str:
            return str(payload.get(found.group(1), ""))

        return re.sub(r"\{\{\s*input\.(\w+)\s*\}\}", repl, text or "")

    async def _run_flow(self, env: str, name: str, body: Any, *, data_plane: bool) -> httpx.Response:
        flow = self.flows.get(env, {}).get(name)
        if flow is None:
            return httpx.Response(404, json={"detail": f"no flow {name!r}"})
        incoming = body.get("input") if isinstance(body, dict) and "input" in body and not data_plane else body
        result = await self._walk(env, flow.get("definition") or {}, incoming or {})
        if data_plane:
            return httpx.Response(200, json=result if isinstance(result, dict) else {"result": result})
        return httpx.Response(200, json={"status": "succeeded", "result": result, "output": result})

    async def _walk(self, env: str, graph: dict[str, Any], incoming: Any) -> Any:
        nodes = {n.get("id"): n for n in graph.get("nodes") or []}
        edges = graph.get("edges") or []
        start = next((n for n in nodes.values() if str((n.get("data") or {}).get("block") or n.get("type") or "").startswith("trigger")), None)
        current = start
        value: Any = incoming
        seen = set()
        while current and current.get("id") not in seen:
            seen.add(current.get("id"))
            data = current.get("data") or {}
            block = data.get("block") or current.get("type") or ""
            config = data.get("config") or current.get("config") or {}
            if block == "transform.template":
                value = self._fill(config.get("template") or "", incoming)
            elif block == "flow.call":
                child = self.flows.get(env, {}).get(config.get("flow"))
                value = await self._walk(env, (child or {}).get("definition") or {}, incoming) if child else None
            elif block == "ai.agent" and self.http is not None:
                ran = await self._mindr(
                    "POST", f"/platform/v1/envs/{env}/agents/{config.get('agent')}/runs", env,
                    json={"input": self._fill(str(config.get("input") or ""), incoming) or "Hi"},
                )
                value = ran
            elif block == "ai.knowledge.add" and self.http is not None:
                value = await self._mindr(
                    "POST", f"/platform/v1/envs/{env}/knowledge-bases/{config.get('base')}/documents", env,
                    json={
                        "text": self._fill(str(config.get("text") or ""), incoming),
                        "title": self._fill(str(config.get("title") or ""), incoming),
                        "source": config.get("source") or "",
                    },
                )
            elif block == "ai.knowledge.search" and self.http is not None:
                found = await self._mindr(
                    "POST", f"/platform/v1/envs/{env}/knowledge-bases/{config.get('base')}/search", env,
                    json={"query": self._fill(str(config.get("query") or ""), incoming)},
                )
                value = {"results": found.get("data") if isinstance(found, dict) else []}
            nxt = next((e.get("target") for e in edges if e.get("source") == current.get("id")), None)
            current = nodes.get(nxt) if nxt else None
        return value
