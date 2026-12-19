"""An in-memory stand-in for the other services' definition routes, plus a little REST."""

from __future__ import annotations

import base64
import json
import re
from typing import Any
from urllib.parse import parse_qs

import httpx
from vetto.engine import evaluate

from nesto.platform.ids import new_ulid

KINDS = {
    "schemas": "name",
    "transformers": "name",
    "policies": "name",
    "resources": "name",
    "routes": "id",
    "flows": "name",
    "buckets": "name",
    "mail-templates": "name",
    "subscriptions": "name",
    "webhooks": "name",
    "inbound-hooks": "slug",
    "schedules": "name",
    "connections": "name",
    "knowledge-bases": "name",
    "agents": "name",
    "realtime-channels": "name",
    "auth/roles": "name",
    "auth/org-permissions": "key",
    "auth/org-roles": "key",
    "auth/machines": "name",
    "ai/providers": "name",
    "ai/models": "alias",
}


def _json(status: int, body: Any) -> httpx.Response:
    return httpx.Response(status, json=body)


class FakeInstance:
    """kessi's registry, tablo/hustl/binx/mindr definitions, tables and rows."""

    def __init__(self, envs: list[str] | None = None, kessi: Any = None) -> None:
        names = envs or ["development"]
        self.kessi = kessi
        if kessi is not None:
            kessi.envs = list(names)
        self.envs: dict[str, dict[str, Any]] = {
            name: {"name": name, "is_default": i == 0, "project_name": "Pawabase", "settings": {}, "auth": {}, "project_id": None}
            for i, name in enumerate(names)
        }
        self.defs: dict[str, dict[str, dict[str, dict[str, Any]]]] = {name: {kind: {} for kind in KINDS} for name in names}
        self.tables: dict[str, dict[str, dict[str, Any]]] = {name: {} for name in names}
        self.rows: dict[str, dict[str, list[dict[str, Any]]]] = {name: {} for name in names}
        self.secrets: dict[str, dict[str, str]] = {name: {} for name in names}
        self.hooks: dict[str, dict[str, dict[str, str]]] = {name: {"webhooks": {}, "inbound_hooks": {}} for name in names}
        self.keys: dict[str, list[dict[str, Any]]] = {name: [] for name in names}
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.migrations: dict[str, list[dict[str, Any]]] = {name: [] for name in names}
        self.jobs: list[dict[str, Any]] = []
        self.users: dict[str, dict[str, dict[str, Any]]] = {name: {} for name in names}
        self.files: dict[str, dict[str, dict[str, bytes]]] = {name: {} for name in names}
        self.reader: list[dict[str, Any]] = []
        self.calls: list[tuple[str, str, Any]] = []
        self.last_headers: dict[str, str] = {}

    def ensure(self, env: str) -> None:
        if env not in self.envs:
            self.envs[env] = {"name": env, "is_default": False, "project_name": "Pawabase", "settings": {}, "auth": {}, "project_id": None}
            if self.kessi is not None and env not in self.kessi.envs:
                self.kessi.envs.append(env)
            self.defs[env] = {kind: {} for kind in KINDS}
            self.tables[env] = {}
            self.rows[env] = {}
            self.secrets[env] = {}
            self.hooks[env] = {"webhooks": {}, "inbound_hooks": {}}
            self.keys[env] = []
            self.migrations[env] = []
            self.users[env] = {}
            self.files[env] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method
        env = request.headers.get("x-environment") or "development"
        self.calls.append((method, path, None))
        self.last_headers = {k.lower(): v for k, v in request.headers.items()}
        body = None
        if request.content:
            kind = (request.headers.get("content-type") or "").split(";")[0].strip()
            if kind in ("", "application/json") or kind.endswith("+json"):
                try:
                    body = json.loads(request.content)
                except (ValueError, UnicodeDecodeError):
                    body = None
        query = {k: v[-1] for k, v in parse_qs(request.url.query.decode()).items()}

        if path == "/openapi.json":
            return _json(200, {"openapi": "3.1.0", "info": {"title": request.url.host, "version": "1"}, "paths": self._service_paths(request.url.host), "components": {}})
        if path in ("/health", "/healthz"):
            return _json(200, {"status": "ok"})
        if path == "/v1/status":
            return _json(200, {"ok": True, "services": {name: {"ok": True} for name in ("api", "auth", "realtime")}})
        if path == "/platform/v1/blocks":
            return _json(404, {"detail": "no fake catalogue"})
        if path == "/platform/v1/runtime":
            return _json(200, {"name": "Pawabase", "app_env": "testing", "projects": [], "environments": list(self.envs.values())})
        if path == "/platform/v1/envs" and method == "GET":
            return _json(200, {"data": list(self.envs.values())})
        if path == "/platform/v1/envs" and method == "POST":
            name = (body or {}).get("name")
            if not name:
                return _json(422, {"detail": "name is required"})
            if name in self.envs:
                return _json(409, {"detail": f"environment {name!r} already exists"})
            self.ensure(name)
            self.envs[name]["settings"] = (body or {}).get("settings") or {}
            self.envs[name]["auth"] = (body or {}).get("auth") or {}
            if request.headers.get("x-pawabase-project"):
                self.envs[name]["project_id"] = request.headers.get("x-pawabase-project")
            return _json(201, {**self.envs[name], "keys": {}})
        match = re.fullmatch(r"/platform/v1/envs/([^/]+)", path)
        if match:
            name = match.group(1)
            if name not in self.envs:
                return _json(404, {"detail": f"no environment {name!r}"})
            if method == "GET":
                return _json(200, self.envs[name])
            if method == "PATCH":
                if body and "settings" in body:
                    from nesto.control.environments.env_settings import validate

                    try:
                        patched = validate(body["settings"] or {})
                    except Exception as exc:  # noqa: BLE001 - HTTPException from validate
                        status = getattr(exc, "status_code", 422)
                        detail = getattr(exc, "detail", str(exc))
                        return _json(status, {"detail": detail})
                    current = dict(self.envs[name].get("settings") or {})
                    current.update(patched)
                    self.envs[name]["settings"] = {k: v for k, v in current.items() if v is not None}
                if body and "auth" in body:
                    self.envs[name]["auth"] = {**(self.envs[name].get("auth") or {}), **(body["auth"] or {})}
                return _json(200, self.envs[name])
            if method == "DELETE":
                if query.get("confirm") != name:
                    return _json(400, {"detail": f"add ?confirm={name} to delete this environment and everyone in it"})
                self.envs.pop(name, None)
                if self.kessi is not None and name in self.kessi.envs:
                    self.kessi.envs.remove(name)
                return _json(200, {"deleted": name})
        if path == "/internal/v1/schema/plan" and method == "POST":
            return _json(200, self._plan(body or {}))
        if path == "/internal/v1/schema/apply" and method == "POST":
            return self._apply(body or {})
        if path == "/internal/v1/hook-secrets":
            target = query.get("env") or env
            return _json(200, self.hooks.get(target) or {"webhooks": {}, "inbound_hooks": {}})
        if path == "/internal/v1/publish" and method == "POST":
            return _json(200, {"ok": True})
        if path.startswith("/internal/v1/realtime/") or path.startswith("/internal/v1/telemetry/"):
            return _json(200, {"data": []})
        if path == "/internal/v1/gateway/usage":
            return _json(200, {"project": {"usage": {"requests": 0}}, "requests": 0})
        if path == "/internal/v1/jobs" and method == "POST":
            job = {"id": new_ulid(), **(body or {})}
            self.jobs.append(job)
            return _json(201, job)
        if path.startswith("/env/v1/secrets"):
            return self._secrets(method, path, env, body)
        if path == "/internal/v1/sql" and method == "POST":
            return self._sql(env, body or {})
        if path.startswith("/rest/"):
            return self._rest(method, path, env, body, request.headers)
        if path.startswith("/platform/v1/envs/"):
            return self._platform(method, path, env, body, query)
        if path.startswith("/admin/v1/"):
            return self._admin(method, path, env, body, query)
        if path.startswith("/auth/v1/"):
            return self._auth(method, path, env, body)
        if path.startswith("/storage/v1/"):
            return self._storage(method, path, env, body, request)
        if path.startswith("/internal/v1/reader/"):
            return self._reader(path, body)
        return _json(404, {"detail": f"no fake for {method} {path}"})

    def _service_paths(self, host: str) -> dict[str, Any]:
        catalog = {
            "kessi.test": {"/auth/v1/signup": {"post": {"operationId": "auth.signup", "responses": {"200": {"description": "ok"}}}}, "/auth/v1/token": {"post": {"operationId": "auth.token", "responses": {"200": {"description": "ok"}}}}, "/auth/v1/recover": {"post": {"operationId": "auth.recover", "responses": {"200": {"description": "ok"}}}}, "/auth/v1/user": {"get": {"operationId": "auth.user", "responses": {"200": {"description": "ok"}}}}},
            "binx.test": {"/storage/v1/object/{bucket}/{key}": {"get": {"operationId": "storage.get", "responses": {"200": {"description": "ok"}}}, "put": {"operationId": "storage.put", "responses": {"200": {"description": "ok"}}}}},
            "pingr.test": {"/realtime/v1/publish": {"post": {"operationId": "realtime.publish", "responses": {"200": {"description": "ok"}}}}},
            "hustl.test": {"/platform/v1/envs/{env}/events": {"post": {"operationId": "events.emit", "responses": {"202": {"description": "Accepted"}}}}},
        }
        return catalog.get(host, {})

    def _platform(self, method: str, path: str, env: str, body: Any, query: dict[str, str]) -> httpx.Response:
        parts = [p for p in path.split("/") if p]
        # platform v1 envs {env} ...
        name = parts[3]
        self.ensure(name)
        rest = parts[4:]
        if rest == ["keys"] and method == "GET":
            return _json(200, {"data": self.keys[name]})
        if rest == ["keys"] and method == "POST":
            key = {"id": new_ulid(), "key": f"pb_sk_{new_ulid()}", **(body or {})}
            self.keys[name].append(key)
            return _json(201, key)
        if rest == ["openapi"]:
            return _json(200, self._openapi(name, query.get("version") or "v1"))
        if rest == ["overview"]:
            return _json(200, {"env": name, "resources": len(self.defs[name]["resources"]), "version": 3})
        if rest == ["jobs"]:
            return _json(200, {"data": []})
        if rest[:1] == ["resources"] and len(rest) == 3 and rest[2] == "schema" and method == "GET":
            resource = rest[1]
            table = self.tables[name].get(resource)
            if table is None:
                return _json(404, {"detail": "no such table"})
            if table.get("dropped"):
                return _json(200, {"state": "dropped", "changes": []})
            return _json(200, {"state": "in_sync", "changes": []})
        if rest[:1] == ["resources"] and len(rest) >= 3 and rest[2] == "records":
            if method == "POST":
                row = {"id": new_ulid(), **(body or {})}
                self.rows[name].setdefault(rest[1], []).append(row)
                return _json(201, row)
            return _json(200, {"data": list(self.rows[name].get(rest[1], []))})
        if rest[:1] == ["resources"] and len(rest) >= 3 and rest[2] == "import" and method == "POST":
            created = 0
            held = self.rows[name].setdefault(rest[1], [])
            known = {str(r.get("id")) for r in held}
            for row in (body or {}).get("rows") or []:
                ident = str(row.get("id") or new_ulid())
                if ident in known and (body or {}).get("mode") != "upsert":
                    continue
                held[:] = [r for r in held if str(r.get("id")) != ident]
                held.append(dict(row))
                known.add(ident)
                created += 1
            return _json(200, {"created": created, "errors": []})
        if rest[:1] == ["resources"] and len(rest) >= 4 and rest[2] == "schema" and rest[3] == "apply":
            return _json(200, {"applied": True})
        if rest[:1] == ["buckets"] and len(rest) >= 3 and rest[2] == "objects":
            bucket = rest[1]
            prefix = query.get("prefix") or ""
            files = [{"key": key} for key in (self.files[name].get(bucket) or {}) if key.startswith(prefix)]
            return _json(200, {"files": files})
        if rest[:1] == ["resources"] and len(rest) >= 3 and rest[2] == "migrate":
            self._make_table(name, rest[1])
            return _json(200, {"ok": True})
        if rest[:1] == ["resources"] and len(rest) >= 4 and rest[2] == "schema" and rest[3] == "drop":
            if rest[1] in self.tables[name]:
                self.tables[name][rest[1]]["dropped"] = True
            self.migrations[name].append({"resource": rest[1], "source": "drop", "changes": [{"op": "drop_table"}]})
            return _json(200, {"dropped": rest[1]})
        if rest == ["schema", "migrations"]:
            return _json(200, {"data": list(reversed(self.migrations[name])), "pending": []})
        if rest == ["snapshots"] and method == "POST":
            snap = {"id": new_ulid(), "status": "complete", "trigger": "before-restore", "include": (body or {}).get("include") or ["definitions"]}
            self.snapshots[snap["id"]] = snap
            return _json(201, snap)
        if not rest:
            return _json(200, self.envs[name])
        kind = rest[0]
        if rest[:2] == ["auth", "users"] and method == "GET":
            return _json(200, {"data": list(self.users[name].values())})
        if rest[:1] == ["auth"] and len(rest) >= 2:
            kind = f"auth/{rest[1]}"
            rest = [kind, *rest[2:]]
        if rest[:1] == ["ai"] and len(rest) >= 2:
            return _json(200, {"data": []})
        if kind == "schemas" and method == "POST" and not (body or {}).get("name"):
            return _json(422, {"detail": "name is required"})
        if kind not in KINDS:
            return _json(404, {"detail": f"no {kind}"})
        if kind not in self.defs[name]:
            self.defs[name][kind] = {}
        store = self.defs[name][kind]
        key_field = KINDS[kind]
        if len(rest) == 1:
            if method == "GET":
                return _json(200, {"data": list(store.values())})
            if method == "POST":
                row = dict(body or {})
                ident = row.get(key_field) or row.get("name") or new_ulid()
                if kind == "routes":
                    ident = row.get("id") or new_ulid()
                    row["id"] = ident
                if ident in store and kind != "routes":
                    return _json(409, {"detail": f"{kind} {ident!r} already exists"})
                store[str(ident)] = row
                if kind == "resources" and (row.get("provision_table") or True):
                    self._make_table(name, row["name"], row)
                if kind == "webhooks" and row.get("secret"):
                    self.hooks[name]["webhooks"][row["name"]] = row["secret"]
                if kind == "inbound-hooks" and row.get("secret"):
                    self.hooks[name]["inbound_hooks"][row.get("slug") or row.get("name")] = row["secret"]
                return _json(201, row)
            if method in ("PUT", "PATCH"):
                row = dict(body or {})
                ident = str(row.get(key_field) or row.get("name") or "")
                if not ident:
                    return _json(422, {"detail": f"{key_field} is required"})
                store[ident] = {**(store.get(ident) or {}), **row, key_field: ident}
                return _json(200, store[ident])
        item = rest[1]
        if method == "GET":
            row = store.get(item) or next((r for r in store.values() if r.get("name") == item or r.get("slug") == item), None)
            return _json(200, row) if row else _json(404, {"detail": "not found"})
        if method in ("PUT", "PATCH"):
            if kind == "auth/org-permissions":
                if item.startswith("org:"):
                    return _json(422, {"detail": "permissions starting with org: are the system's own"})
                if not re.fullmatch(r"[a-z][a-z0-9_-]*(\.[a-z0-9_-]+)*", item) or len(item) > 100:
                    return _json(422, {"detail": "a permission is lowercase words joined by dots, like invoices.write"})
            row = dict(body or {})
            if kind == "routes":
                row["id"] = item
            elif key_field not in row:
                row[key_field] = item
            store[item] = {**(store.get(item) or {}), **row}
            if kind == "resources":
                self._make_table(name, row.get("name") or item, store[item], keep=True)
            return _json(200, store[item])
        if method == "DELETE":
            store.pop(item, None)
            return _json(200, {"deleted": item})
        return _json(404, {"detail": "not found"})

    def _make_table(self, env: str, resource: str, definition: dict[str, Any] | None = None, *, keep: bool = False) -> None:
        definition = definition or self.defs[env]["resources"].get(resource) or {"name": resource, "fields": []}
        current = self.tables[env].get(resource) or {"fields": {}, "dropped": False}
        fields = {f["name"]: f for f in definition.get("fields") or [] if f.get("name")}
        if keep:
            added = [field for field in fields if field not in (current.get("fields") or {})]
            current["fields"] = {**current.get("fields", {}), **fields}
            for row in self.rows[env].get(resource, []):
                for field in added:
                    row.setdefault(field, None)
        else:
            current["fields"] = fields
        current["dropped"] = False
        current["definition"] = definition
        self.tables[env][resource] = current
        self.rows[env].setdefault(resource, [])
        self.migrations[env].append({"resource": resource, "source": "initial", "changes": [{"op": "create_table"}]})

    def _plan(self, body: dict[str, Any]) -> dict[str, Any]:
        env = body.get("env") or "development"
        self.ensure(env)
        data, problems = [], []
        for row in body.get("resources") or []:
            name = row.get("name")
            if not name:
                problems.append("resource without a name")
                continue
            table = self.tables[env].get(name)
            changes = []
            wanted = {f["name"]: f for f in row.get("fields") or [] if f.get("name")}
            if table is None or table.get("dropped"):
                changes.append({"id": f"{name}:create_table", "op": "create_table", "column": None, "detail": f"create table {name}", "blocked": None})
            else:
                held = table.get("fields") or {}
                rows = self.rows[env].get(name) or []
                for field, spec in wanted.items():
                    if field not in held:
                        blocked = None
                        if spec.get("required") and spec.get("default") is None and rows:
                            blocked = f"{name} already has rows, so a required column with no default cannot be added"
                        changes.append({"id": f"{name}:add:{field}", "op": "add_column", "column": field, "detail": f"add column {field}", "blocked": blocked})
                    elif (held[field].get("type") or "string") != (spec.get("type") or "string"):
                        changes.append({"id": f"{name}:retype:{field}", "op": "retype_column", "column": field, "detail": f"retype column {field}", "blocked": None})
                for field in held:
                    if field not in wanted:
                        changes.append({"id": f"{name}:drop:{field}", "op": "drop_column", "column": field, "detail": f"drop column {field}", "blocked": None})
            data.append({"resource": name, "changes": changes})
        return {"data": data, "problems": problems}

    def _apply(self, body: dict[str, Any]) -> httpx.Response:
        env = body.get("env") or "development"
        resource = body.get("resource") or {}
        name = resource.get("name")
        if not name:
            return _json(422, {"detail": "resource is required"})
        self.ensure(env)
        self._make_table(env, name, resource, keep=True)
        return _json(200, {"migration": {"id": new_ulid(), "number": len(self.migrations[env])}})

    def _secrets(self, method: str, path: str, env: str, body: Any) -> httpx.Response:
        self.ensure(env)
        parts = [p for p in path.split("/") if p]
        if parts[-1] == "secrets" and method == "GET":
            return _json(200, {"data": [{"name": n} for n in self.secrets[env]]})
        name = parts[3] if len(parts) > 3 else ""
        if path.endswith("/value"):
            name = parts[3]
            if name not in self.secrets[env]:
                return _json(404, {"detail": "no such secret"})
            return _json(200, {"value": self.secrets[env][name]})
        if method == "PUT":
            self.secrets[env][name] = (body or {}).get("value") or ""
            return _json(200, {"name": name})
        if method == "GET":
            return _json(200, {"name": name, "set": name in self.secrets[env]})
        return _json(404, {"detail": "no such secret"})

    def _openapi(self, env: str, version: str) -> dict[str, Any]:
        from nesto.control.apidocs.environment import environment_document
        from nesto.control.apidocs.state import of_rows

        paths: dict[str, Any] = {}
        schemas: dict[str, Any] = {}
        prefix = f"/rest/{version}"
        page = [{"name": n, "in": "query", "schema": {"type": "integer" if n != "sort" else "string"}} for n in ("page", "per_page", "sort")]
        for name, resource in self.defs[env]["resources"].items():
            fields = {f["name"]: {"type": {"integer": "integer", "number": "number", "boolean": "boolean"}.get(f.get("type"), "string"), **({"enum": f["enum"]} if f.get("enum") else {})} for f in resource.get("fields") or []}
            required = [f["name"] for f in resource.get("fields") or [] if f.get("required")]
            schema_name = name[:1].upper() + name[1:]
            schemas[schema_name] = {"type": "object", "properties": {"id": {"type": "string"}, "created_at": {"type": "string"}, "updated_at": {"type": "string"}, **fields}}
            record = {"$ref": f"#/components/schemas/{schema_name}"}
            paths[f"{prefix}/{name}"] = {
                "get": {"operationId": f"{name}.list", "parameters": list(page), "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": {"type": "object", "properties": {"data": {"type": "array", "items": record}, "total": {"type": "integer"}}}}}}}},
                "post": {"operationId": f"{name}.create", "requestBody": {"content": {"application/json": {"schema": {"type": "object", "properties": fields, "required": required}}}}, "responses": {"201": {"description": "created", "content": {"application/json": {"schema": record}}}}},
            }
            paths[f"{prefix}/{name}/{{id}}"] = {
                "get": {"operationId": f"{name}.get", "parameters": [{"name": "id", "in": "path"}], "responses": {"200": {"description": "ok", "content": {"application/json": {"schema": record}}}}},
            }
        for route in self.defs[env]["routes"].values():
            path = f"{prefix}{route.get('path')}"
            method = str(route.get("method") or "GET").lower()
            paths.setdefault(path, {})[method] = {"operationId": f"route.{route.get('handler')}", "responses": {"200": {"description": "ok"}}}
        compiled = {"openapi": "3.1.0", "info": {"title": f"{env} API", "version": version}, "paths": paths, "components": {"schemas": schemas}}
        found = self.envs.get(env) or {}
        state = of_rows(
            env,
            settings=found.get("settings") or {},
            project_name=found.get("project_name") or "Pawabase",
            resources=list(self.defs[env]["resources"].values()),
            flows=list(self.defs[env]["flows"].values()),
            routes=list(self.defs[env]["routes"].values()),
        )
        return environment_document(compiled, state, prefix)

    def _caller(self, headers: Any) -> dict[str, Any]:
        auth = ""
        if headers is not None:
            auth = headers.get("authorization") or headers.get("Authorization") or ""
        user_id, roles = None, []
        if str(auth).lower().startswith("bearer "):
            token = str(auth).split(" ", 1)[1]
            try:
                payload = json.loads(base64.urlsafe_b64decode(token.split(".")[1] + "=="))
                user_id = payload.get("sub")
                roles = list(payload.get("roles") or [])
            except (ValueError, IndexError, json.JSONDecodeError):
                user_id = None
        return {"user_id": user_id, "id": user_id, "roles": roles, "authenticated": bool(user_id), "role": "authenticated" if user_id else "anon"}

    def _allows(self, env: str, policy: Any, row: dict[str, Any] | None, headers: Any) -> bool:
        if policy in (None, "", "public", True):
            return True
        auth = self._caller(headers)
        if policy == "authenticated":
            return bool(auth["authenticated"])
        condition = policy
        if isinstance(policy, str):
            held = self.defs[env]["policies"].get(policy) or {}
            condition = held.get("condition", held)
        if condition in (None, "", "public", True):
            return True
        try:
            return bool(evaluate(condition, {"auth": auth, "record": row or {}, "input": {}, "request": {}, "env": {"name": env}}))
        except Exception:  # noqa: BLE001 - a policy the fake cannot read refuses the row
            return False

    def _rest(self, method: str, path: str, env: str, body: Any, headers: Any = None) -> httpx.Response:
        self.ensure(env)
        parts = [p for p in path.split("/") if p]
        version, rest = parts[1], parts[2:]
        if not re.fullmatch(r"v[1-9][0-9]*", version or ""):
            return _json(404, {"detail": "unknown version"})
        if not rest:
            return _json(404, {"detail": "not found"})
        table = rest[0]
        # custom route: /rest/v1/{resource}/{id}/{action} or a declared route path
        if len(rest) >= 2:
            for route in self.defs[env]["routes"].values():
                pattern = "^" + re.sub(r"\{[^}]+\}", r"[^/]+", route.get("path") or "") + "$"
                local = "/" + "/".join(rest)
                if re.fullmatch(pattern, local) and str(route.get("method") or "GET").upper() == method:
                    return self._run_route(env, route, rest, body)
        if table not in self.defs[env]["resources"]:
            return _json(404, {"detail": "not found"})
        answer = self._table_rest(method, path, env, body)
        resource = self.defs[env]["resources"][table]
        operation = "list" if method == "GET" and len(rest) == 1 else "get" if method == "GET" else method.lower()
        policy = ((resource.get("operations") or {}).get(operation) or {}).get("policy")
        if answer.status_code == 200 and method == "GET" and len(rest) == 1:
            fields = {f["name"] for f in (resource.get("fields") or [])} | {"id", "created_at", "updated_at"}
            payload = answer.json()
            payload["data"] = [{k: v for k, v in row.items() if k in fields} for row in payload["data"] if self._allows(env, policy, row, headers)]
            return _json(200, payload)
        if answer.status_code == 200 and method == "GET" and len(rest) == 2 and not self._allows(env, policy, answer.json(), headers):
            return _json(404, {"detail": "not found"})
        return answer

    def _table_rest(self, method: str, path: str, env: str, body: Any) -> httpx.Response:
        self.ensure(env)
        parts = [p for p in path.split("/") if p]
        rest = parts[2:]
        if not rest:
            return _json(404, {"detail": "not found"})
        table = rest[0]
        if table not in self.tables[env] or self.tables[env][table].get("dropped"):
            return _json(404, {"detail": "not found"})
        rows = self.rows[env].setdefault(table, [])
        if method == "GET" and len(rest) == 1:
            return _json(200, {"data": rows})
        if method == "POST" and len(rest) == 1:
            row = {"id": new_ulid(), **(body or {})}
            rows.append(row)
            return _json(201, row)
        if method == "GET" and len(rest) == 2:
            found = next((r for r in rows if str(r.get("id")) == rest[1]), None)
            return _json(200, found) if found else _json(404, {"detail": "not found"})
        return _json(404, {"detail": "not found"})

    def _sql(self, env: str, body: dict[str, Any]) -> httpx.Response:
        self.ensure(env)
        sql = str(body.get("sql") or "")
        params = body.get("params") or []
        table = None
        match = re.search(r'(?:FROM|INTO)\s+"([^"]+)"', sql, re.I)
        if match:
            table = match.group(1)
        if sql.strip().upper().startswith("SELECT") and "setval" not in sql.lower():
            rows = list(self.rows[env].get(table or "", []))
            columns = list(rows[0]) if rows else ["id"]
            return _json(200, {"columns": columns, "rows": rows, "row_count": len(rows)})
        if sql.strip().upper().startswith("INSERT") and table:
            incoming = json.loads(params[0]) if params else []
            held = self.rows[env].setdefault(table, [])
            known = {str(r.get("id")) for r in held}
            written = []
            for row in incoming:
                ident = str(row.get("id") or new_ulid())
                if ident in known and "ON CONFLICT DO NOTHING" in sql:
                    continue
                held.append(dict(row))
                known.add(ident)
                written.append({"id": ident})
            return _json(200, {"columns": ["id"], "rows": written, "row_count": len(written)})
        return _json(200, {"columns": [], "rows": [], "row_count": 0})

    def _admin(self, method: str, path: str, env: str, body: Any, query: dict[str, str]) -> httpx.Response:
        parts = [p for p in path.split("/") if p]
        target = parts[3] if len(parts) > 3 and parts[2] == "envs" else env
        self.ensure(target)
        if parts[-1] == "restore" and method == "POST":
            identities = (body or {}).get("identities") or {}
            created = updated = 0
            for user in identities.get("users") or []:
                ident = str(user.get("id"))
                if ident in self.users[target] or any(u.get("email") == user.get("email") for u in self.users[target].values()):
                    existing = next((u for u in self.users[target].values() if u.get("email") == user.get("email")), self.users[target].get(ident))
                    if existing:
                        existing.update(user)
                        updated += 1
                        continue
                self.users[target][ident] = dict(user)
                created += 1
            return _json(200, {"users": {"created": created, "updated": updated}, "warnings": []})
        if parts[-1] == "users" and method == "GET":
            rows = list(self.users[target].values())
            search = (query.get("search") or "").lower()
            if search:
                rows = [u for u in rows if search in str(u.get("email") or "").lower()]
            return _json(200, {"data": rows})
        if "auth" in parts and parts[-1] == "users":
            return _json(200, {"data": list(self.users[target].values())})
        return _json(200, {"data": list(self.users[target].values())})

    def _auth(self, method: str, path: str, env: str, body: Any) -> httpx.Response:
        self.ensure(env)
        if path.endswith("/token") and method == "POST":
            email = (body or {}).get("email")
            password = (body or {}).get("password")
            user = next((u for u in self.users[env].values() if u.get("email") == email), None)
            if user is None:
                return _json(400, {"detail": "invalid email or password"})
            stored = str(user.get("password") or "")
            ok = stored == password
            if stored.startswith("pbimport$"):
                from nesto.control.importer.passwords import verify

                ok = verify(password, stored)
                if ok:
                    user["password"] = "pb$" + password
            elif stored.startswith("$2"):
                from tests.control.hashes import bcrypt

                try:
                    ok = bcrypt().checkpw(password.encode(), stored.replace("$2y$", "$2b$").encode())
                except ValueError:
                    ok = False
            if not ok:
                return _json(400, {"detail": "invalid email or password"})
            answer = {"access_token": "t", "token_type": "bearer"}
            if user.get("mfa_enabled") or user.get("mfa_factors"):
                answer["mfa_required"] = True
            return _json(200, answer)
        return _json(200, {"access_token": "t", "token_type": "bearer"})

    def _storage(self, method: str, path: str, env: str, body: Any, request: httpx.Request) -> httpx.Response:
        self.ensure(env)
        parts = [p for p in path.split("/") if p]
        if parts[:3] == ["storage", "v1", "object"] and len(parts) >= 5:
            bucket, key = parts[3], "/".join(parts[4:])
            held = self.files[env].setdefault(bucket, {})
            if method == "HEAD":
                return httpx.Response(200 if key in held else 404)
            if method == "PUT":
                held[key] = request.content or b""
                return _json(200, {"url": path, "key": key})
            if method == "GET":
                if key not in held:
                    return _json(404, {"detail": "no such object"})
                return httpx.Response(200, content=held[key], headers={"content-type": "image/png"})
        return httpx.Response(200, content=b"\x89PNG\r\n\x1a\n", headers={"content-type": "image/png"})

    def _reader(self, path: str, body: Any) -> httpx.Response:
        held = dict(body or {})
        self.reader.append({"path": path, **held})
        key = held.get("key") or ""
        if key != "sk-reader-secret-123":
            return _json(401, {"detail": f"Incorrect API key provided: {key}", "upstream_status": 401})
        if path.endswith("/models"):
            return _json(200, {"data": [{"id": "chat-1", "kind": "chat", "label": "Chat one"}, {"id": "embed-1", "kind": "embedding", "label": ""}]})
        return _json(200, {"output": 'Use `pawabase.from("items").perPage(20)`.'})

    def _run_route(self, env: str, route: dict[str, Any], rest: list[str], body: Any) -> httpx.Response:
        handler = route.get("handler")
        flow = self.defs[env]["flows"].get(handler) or {}
        definition = flow.get("definition") or {}
        nodes = {n["id"]: n for n in definition.get("nodes") or []}
        record_id = rest[1] if len(rest) > 1 else None
        table = rest[0]
        row = next((r for r in self.rows[env].get(table, []) if str(r.get("id")) == str(record_id)), None)
        if row is None:
            for node in nodes.values():
                data = node.get("data") or {}
                if data.get("block") == "error.raise":
                    config = data.get("config") or {}
                    return _json(int(config.get("status") or 404), {"error": config.get("code") or "error", "message": config.get("message") or "No such order"})
            return _json(404, {"detail": "not found"})
        return _json(200, row)


def transport(fake: FakeInstance) -> httpx.MockTransport:
    return httpx.MockTransport(fake.handle)
