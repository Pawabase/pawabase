"""Stand-ins for tablo, Functions and Bachs, so delivery's tests run without the other services."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, datetime
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx

TABLO = "tablo"
BACHS_HOSTS = {"sandbox-api.bachs.io", "api.bachs.io"}


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (dict, list)):
        return json.dumps(value, default=str)
    return value


def _row(cursor: sqlite3.Cursor, raw: sqlite3.Row | tuple) -> dict[str, Any]:
    names = [c[0] for c in cursor.description]
    return {name: raw[i] for i, name in enumerate(names)}

env = "development"


def legacy(path: str) -> str:
    """A management path as the old stand-ins read it: ``/rest/v1/manage/x`` is ``/platform/v1/envs/development/x``."""
    for prefix in ("/rest/v1/manage", "/functions/v1/manage"):
        if path == prefix or path.startswith(prefix + "/"):
            return "/platform/v1/envs/development" + path[len(prefix):]
    return path


class FakeTablo:
    """Tablo's definitions, records and ``/internal/v1/sql``, held in SQLite."""

    def __init__(self) -> None:
        self.resources: dict[str, dict[str, dict[str, Any]]] = {}
        self.db: dict[str, sqlite3.Connection] = {}

    def _conn(self) -> sqlite3.Connection:
        if "pb" not in self.db:
            conn = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None)
            conn.row_factory = sqlite3.Row
            self.db["pb"] = conn
        return self.db["pb"]

    def env_of(self) -> dict[str, dict[str, Any]]:
        return self.resources.setdefault("pb", {})

    def view(self, item: dict[str, Any]) -> dict[str, Any]:
        fields = item.get("fields") or item.get("fields_") or []
        return {**item, "fields": fields, "fields_": fields, "table": item.get("table") or item["name"]}

    def _create_table(self, item: dict[str, Any]) -> None:
        table = item.get("table") or item["name"]
        cols = ['"id" TEXT PRIMARY KEY']
        for field in item.get("fields") or item.get("fields_") or []:
            name = field["name"]
            unique = " UNIQUE" if field.get("unique") else ""
            cols.append(f'"{name}"{unique}')
        if item.get("timestamps", True):
            cols.extend(['"created_at"', '"updated_at"'])
        sql = f'CREATE TABLE IF NOT EXISTS "{table}" ({", ".join(cols)})'
        self._conn().execute(sql)
        self._conn().commit()

    def _sync_columns(self, item: dict[str, Any]) -> None:
        table = item.get("table") or item["name"]
        have = {row[1] for row in self._conn().execute(f'PRAGMA table_info("{table}")')}
        if not have:
            self._create_table(item)
            return
        for field in item.get("fields") or item.get("fields_") or []:
            if field["name"] not in have:
                self._conn().execute(f'ALTER TABLE "{table}" ADD COLUMN "{field["name"]}"')
        self._conn().commit()

    def drop_table(self, name: str) -> None:
        item = self.env_of().get(name)
        table = (item or {}).get("table") or name
        self._conn().execute(f'DROP TABLE IF EXISTS "{table}"')
        self._conn().commit()

    def recreate(self, name: str) -> None:
        item = self.env_of()[name]
        self.drop_table(name)
        self._create_table(item)

    def columns(self, name: str) -> set[str]:
        item = self.env_of().get(name) or {"name": name}
        table = item.get("table") or name
        return {row[1] for row in self._conn().execute(f'PRAGMA table_info("{table}")')}

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        parsed = urlparse(str(request.url))
        path, method = legacy(parsed.path), request.method
        if path == "/internal/v1/sql" and method == "POST":
            body = json.loads(request.content or b"{}")
            return self._sql(body.get("sql") or "", body.get("params") or [], bool(body.get("write")))
        match = re.fullmatch(r"/platform/v1/envs/([^/]+)/resources(?:/([^/]+)(?:/records)?)?", path)
        if match:
            name = match.group(2)
            records = path.endswith("/records")
            return self._resources(name, method, request, records)
        rest = re.fullmatch(r"/rest/v1/([^/]+)(?:/([^/]+))?", path)
        if rest and rest.group(1) != "bachs":
            return self._rest(rest.group(1), rest.group(2), method, request)
        return None

    def _resources(self, name: str | None, method: str, request: httpx.Request, records: bool) -> httpx.Response:
        held = self.env_of()
        if name is None:
            if method == "GET":
                return httpx.Response(200, json={"data": [self.view(item) for item in held.values()]})
            if method == "POST":
                body = json.loads(request.content or b"{}")
                if body["name"] in held:
                    return httpx.Response(409, json={"detail": "resource already exists"})
                item = self.view({**body, "operations": body.get("operations") or {}, "timestamps": body.get("timestamps", True)})
                held[item["name"]] = item
                self._create_table(item)
                return httpx.Response(201, json=item)
        item = held.get(name or "")
        if records:
            if item is None:
                return httpx.Response(404, json={"detail": "no such resource"})
            table = item.get("table") or item["name"]
            rows = [_row_dict(r) for r in self._conn().execute(f'SELECT * FROM "{table}"')]
            hidden = {f["name"] for f in item.get("fields") or [] if f.get("write_only")}
            data = [{k: _decode(v) for k, v in row.items() if k not in hidden} for row in rows]
            q = parse_qs(urlparse(str(request.url)).query)
            if q.get("q"):
                needle = q["q"][0]
                data = [row for row in data if needle in json.dumps(row, default=str)]
            return httpx.Response(200, json={"data": data, "total": len(data)})
        if item is None:
            return httpx.Response(404, json={"detail": f"no resource {name!r}"})
        if method == "GET":
            return httpx.Response(200, json=self.view(item))
        if method == "PUT":
            body = json.loads(request.content or b"{}")
            updated = self.view({**item, **body, "name": name})
            held[name] = updated
            self._sync_columns(updated)
            return httpx.Response(200, json=updated)
        if method == "DELETE":
            held.pop(name, None)
            self.drop_table(name)
            return httpx.Response(204)
        return httpx.Response(405, json={"detail": "method not allowed"})

    def _rest(self, name: str, record_id: str | None, method: str, request: httpx.Request) -> httpx.Response:
        item = self.env_of().get(name)
        if item is None:
            return httpx.Response(404, json={"detail": "Not Found"})
        ops = item.get("operations") or {}
        user = _user_of(request)
        if method in ("POST", "PATCH", "PUT", "DELETE"):
            op = {"POST": "create", "PATCH": "update", "PUT": "update", "DELETE": "delete"}[method]
            if not (ops.get(op) or {}).get("enabled"):
                return httpx.Response(405, json={"detail": "method not allowed"})
        if method == "GET":
            if not (ops.get("list" if record_id is None else "get") or {}).get("enabled", True):
                return httpx.Response(403, json={"detail": "forbidden"})
            table = item.get("table") or name
            rows = [_row_dict(r) for r in self._conn().execute(f'SELECT * FROM "{table}"')]
            hidden = {f["name"] for f in item.get("fields") or [] if f.get("write_only")}
            policy = ((ops.get("list") or {}).get("policy") or "")
            data = []
            for row in rows:
                shown = {k: _decode(v) for k, v in row.items() if k not in hidden}
                if policy.startswith("owner:") and user and shown.get(policy.split(":", 1)[1]) != user:
                    continue
                data.append(shown)
            return httpx.Response(200, json={"data": data})
        return httpx.Response(405, json={"detail": "method not allowed"})

    def _sql(self, statement: str, params: list[Any], write: bool) -> httpx.Response:
        sql = statement
        values = [_plain(v) for v in params]
        for i in range(len(values), 0, -1):
            sql = sql.replace(f"${i}", "?")
        try:
            cursor = self._conn().execute(sql, values)
            rows = [_row_dict(r) for r in cursor.fetchall()] if cursor.description else []
            if write:
                self._conn().commit()
        except sqlite3.IntegrityError as exc:
            return httpx.Response(400, json={"detail": f"IntegrityError: {exc}"})
        except sqlite3.Error as exc:
            return httpx.Response(400, json={"detail": f"{type(exc).__name__}: {exc}"})
        return httpx.Response(200, json={"columns": list(rows[0]) if rows else [], "rows": rows, "row_count": len(rows)})


def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def _decode(value: Any) -> Any:
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _user_of(request: httpx.Request) -> str | None:
    auth = request.headers.get("authorization") or ""
    if not auth.lower().startswith("bearer "):
        return None
    token = auth.split(" ", 1)[1]
    try:
        payload = token.split(".")[1]
        pad = "=" * (-len(payload) % 4)
        import base64

        claims = json.loads(base64.urlsafe_b64decode(payload + pad))
        return str(claims.get("sub") or "")
    except Exception:  # noqa: BLE001
        return None


class FakeFunctions:
    """The project's functions (``deployed``: what each answers, as ``(status, body)``, to what it is sent) and the events seen."""

    def __init__(self) -> None:
        self.deployed: dict[str, Callable[[dict[str, Any]], tuple[int, Any]]] = {}
        self.events: list[dict[str, Any]] = []

    def handle(self, request: httpx.Request) -> httpx.Response | None:
        parsed = urlparse(str(request.url))
        path = parsed.path
        if path == "/functions/v1/manage/functions":
            return httpx.Response(200, json={"data": [{"name": name} for name in self.deployed]})
        if called := re.fullmatch(r"/functions/v1/([^/]+)", path):
            status, body = self.deployed[called.group(1)](json.loads(request.content or b"{}"))
            return httpx.Response(status, json=body)
        if path.endswith("/events"):
            name = parse_qs(parsed.query).get("name", [None])[0]
            return httpx.Response(200, json={"data": [e for e in self.events if name in (None, e.get("name"))]})
        return None

    def remember(self, event: dict[str, Any]) -> None:
        self.events.append({"name": event.get("type"), "payload": event.get("data") or {}, "env": event.get("env"), "id": event.get("id")})


class FakeInstance:
    """One transport for control's outbound calls: tablo, Functions, and optionally Bachs."""

    def __init__(self) -> None:
        self.tablo = FakeTablo()
        self.functions = FakeFunctions()
        self.bachs = None

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host or ""
        if self.bachs is not None and host in BACHS_HOSTS:
            return self.bachs(request)
        if host.startswith("tablo") or request.url.port == 29653:
            found = self.tablo.handle(request)
            if found is not None:
                return found
        if host.startswith("functions"):
            found = self.functions.handle(request)
            if found is not None:
                return found
        found = self.tablo.handle(request) or self.functions.handle(request)
        if found is not None:
            return found
        return httpx.Response(599, json={"detail": f"no fake for {request.method} {request.url}"})
