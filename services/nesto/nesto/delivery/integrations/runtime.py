"""What the integrations ran on inside the monolith, now through the other services.

The project's tables are tablo's: rows are read and written with ``POST /internal/v1/sql`` (so Pawabase's write-only bookkeeping columns
are reachable), and each write is announced as ``<resource>.created|updated`` the way tablo announces its own. Definitions come from tablo
(``resources``) and hustl (``flows``, ``routes``, ``inbound-hooks``); a flow is called with ``POST /flows/v1/{name}``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from rows import DataUnavailable

from nesto.container import Nesto
from nesto.delivery.integrations.models import Integration
from nesto.delivery.integrations.outbound import request_with_retries
from nesto.platform.ids import new_ulid


class FlowError(Exception):
    """A refusal the caller sees: ``{"error": code, "message": message}`` with *status*."""

    def __init__(self, message: str, status: int = 400, code: str = "flow_error") -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


class ServiceError(Exception):
    """Another service refused a call."""

    def __init__(self, status: int, body: Any) -> None:
        super().__init__(f"answered {status}: {body}")
        self.status = status
        self.body = body


class RowError(Exception):
    """A row could not be written. ``code`` is ``unique_violation`` when a unique column already holds the value."""

    def __init__(self, message: str, code: str = "write_failed") -> None:
        super().__init__(message)
        self.code = code


@dataclass
class ResourceDef:
    """A table's definition as tablo keeps it."""

    name: str
    table: str
    fields_: list[dict[str, Any]] = field(default_factory=list)
    operations: dict[str, Any] = field(default_factory=dict)
    timestamps: bool = True
    events: bool = True
    realtime: bool = False

    @classmethod
    def of(cls, item: dict[str, Any]) -> ResourceDef:
        return cls(
            item["name"],
            item.get("table") or item["name"],
            list(item.get("fields") or item.get("fields_") or []),
            dict(item.get("operations") or {}),
            bool(item.get("timestamps", True)),
            bool(item.get("events", True)),
            bool(item.get("realtime", False)),
        )


@dataclass
class IntegrationState:
    """An environment as the integrations see it: its tables, its flows and its installed integrations."""

    env_name: str
    platform: Nesto
    resources: dict[str, ResourceDef] = field(default_factory=dict)
    flows: set[str] = field(default_factory=set)
    integrations: dict[str, Integration] = field(default_factory=dict)


async def call(n: Nesto, service: str, method: str, path: str, env: str, **kwargs: Any) -> Any:
    """A call to another service; its JSON answer, or :class:`ServiceError`."""
    response = await n.call(service, method, path, env=env, **kwargs)
    body = response.json() if response.content else None
    if response.status_code >= 400:
        raise ServiceError(response.status_code, body)
    return body


async def definitions(n: Nesto, service: str, env: str, kind: str) -> list[dict[str, Any]]:
    found = await call(n, service, "GET", f"/platform/v1/envs/{env}/{kind}", env)
    return list(found.get("data") or []) if isinstance(found, dict) else list(found or [])


async def resources(n: Nesto, env: str) -> dict[str, ResourceDef]:
    return {item["name"]: ResourceDef.of(item) for item in await definitions(n, "tablo", env, "resources")}


async def load_state(n: Nesto, env: str) -> IntegrationState:
    flows = {item["name"] for item in await definitions(n, "hustl", env, "flows")}
    installed = {row.key: row for row in await Integration.filter(env=env)}
    return IntegrationState(env, n, await resources(n, env), flows, installed)


def _jsonable(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.isoformat()
    return value


async def sql(n: Nesto, env: str, statement: str, params: list[Any], *, write: bool = False) -> list[dict[str, Any]]:
    try:
        if n.data is not None:
            found = await n.data.sql(env, statement, [_jsonable(v) for v in params], write=write)
        else:
            found = await call(n, "tablo", "POST", "/internal/v1/sql", env, json={"env": env, "sql": statement, "params": [_jsonable(v) for v in params], "write": write})
    except DataUnavailable as exc:
        raise RowError(str(exc)) from exc
    except ServiceError as exc:
        text = json.dumps(exc.body, default=str)
        if "unique" in text.lower() or "duplicate" in text.lower():
            raise RowError(text, "unique_violation") from exc
        raise RowError(text) from exc
    return list(found.get("rows") or [])


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class Runtime:
    """One integration action in one environment, as someone (``auth``)."""

    def __init__(self, platform: Nesto, state: IntegrationState, *, auth: dict[str, Any], request_id: str | None = None) -> None:
        self.platform = platform
        self.state = state
        self.auth = auth
        self.request_id = request_id

    @property
    def env(self) -> str:
        return self.state.env_name

    def _value(self, resource: ResourceDef, name: str, value: Any) -> Any:
        kind = next((f.get("type") for f in resource.fields_ if f.get("name") == name), None)
        return json.dumps(value, default=str) if kind == "json" and value is not None else value

    def _row(self, resource: ResourceDef, row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        for f in resource.fields_:
            value = out.get(f.get("name"))
            if f.get("type") == "json" and isinstance(value, str):
                try:
                    out[f["name"]] = json.loads(value)
                except ValueError:
                    pass
            elif f.get("type") == "boolean" and value is not None and not isinstance(value, bool):
                out[f["name"]] = value in (1, "1", "true", "t", "True")
        return out

    def _where(self, resource: ResourceDef, filters: dict[str, Any], params: list[Any]) -> str:
        parts = []
        for name, value in filters.items():
            if value is None:
                parts.append(f"{_quote(name)} IS NULL")
            else:
                params.append(self._value(resource, name, value))
                parts.append(f"{_quote(name)} = ${len(params)}")
        return (" WHERE " + " AND ".join(parts)) if parts else ""

    async def resource_list(self, name: str, *, filters: dict[str, Any] | None = None, limit: int = 50) -> dict[str, Any]:
        resource = self.state.resources[name]
        params: list[Any] = []
        where = self._where(resource, filters or {}, params)
        order = "created_at DESC, id DESC" if resource.timestamps else "id DESC"
        rows = await sql(self.platform, self.env, f"SELECT *, count(*) OVER () AS __total FROM {_quote(resource.table)}{where} ORDER BY {order} LIMIT {int(limit)}", params)
        total = int(rows[0]["__total"]) if rows else 0
        return {"data": [self._row(resource, {k: v for k, v in row.items() if k != "__total"}) for row in rows], "total": total}

    async def get(self, name: str, id: Any) -> dict[str, Any] | None:
        rows = (await self.resource_list(name, filters={"id": id}, limit=1))["data"]
        return rows[0] if rows else None

    async def resource_create(self, name: str, values: dict[str, Any]) -> dict[str, Any]:
        resource = self.state.resources[name]
        values = {"id": new_ulid(), **values}
        if resource.timestamps:
            now = datetime.now(UTC)
            values |= {"created_at": now, "updated_at": now}
        columns = ", ".join(_quote(k) for k in values)
        params = [self._value(resource, k, v) for k, v in values.items()]
        marks = ", ".join(f"${i}" for i in range(1, len(params) + 1))
        rows = await sql(self.platform, self.env, f"INSERT INTO {_quote(resource.table)} ({columns}) VALUES ({marks}) RETURNING *", params, write=True)
        row = self._row(resource, rows[0])
        await self.after_write(name, "created", row)
        return row

    async def update_if(self, name: str, id: Any, changes: dict[str, Any], expected: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Change a row only while it still matches *expected*; the row as written, or ``None`` when it no longer matched. Not announced."""
        resource = self.state.resources[name]
        changes = dict(changes)
        if resource.timestamps:
            changes["updated_at"] = datetime.now(UTC)
        params = [self._value(resource, k, v) for k, v in changes.items()]
        sets = ", ".join(f"{_quote(k)} = ${i}" for i, k in enumerate(changes, 1))
        where = self._where(resource, {"id": id, **(expected or {})}, params)
        rows = await sql(self.platform, self.env, f"UPDATE {_quote(resource.table)} SET {sets}{where} RETURNING *", params, write=True)
        return self._row(resource, rows[0]) if rows else None

    async def resource_update(self, name: str, id: Any, changes: dict[str, Any]) -> dict[str, Any]:
        row = await self.update_if(name, id, changes)
        if row is None:
            raise FlowError(f"No such row in {name}", 404, "not_found")
        await self.after_write(name, "updated", row)
        return row

    async def after_write(self, name: str, change: str, row: dict[str, Any]) -> None:
        """Announce a change the way tablo announces its own."""
        resource = self.state.resources[name]
        if not (resource.events or resource.realtime):
            return
        data = {"resource": name, "change": change, "record": public_record(resource, row), "events": resource.events, "realtime": resource.realtime}
        await self.platform.events.emit(self.env, f"{name}.{change}", data, actor=self.auth.get("user_id"), subject=str(row.get("id") or ""))

    async def call_flow(self, name: str, payload: dict[str, Any]) -> Any:
        try:
            found = await call(self.platform, "hustl", "POST", f"/flows/v1/{name}", self.env, json=payload)
        except ServiceError as exc:
            body = exc.body if isinstance(exc.body, dict) else {}
            raise FlowError(str(body.get("message") or body.get("detail") or exc), exc.status, str(body.get("error") or "flow_failed")) from exc
        if isinstance(found, dict) and found.get("error") and found.get("status") in ("failed", "error"):
            raise FlowError(str(found.get("message") or found.get("error")), int(found.get("status_code") or 400), str(found.get("error")))
        if isinstance(found, dict) and "output" in found and not any(k in found for k in ("amount", "allow", "metadata", "currency")):
            return found.get("output")
        if isinstance(found, dict) and set(found) <= {"data", "status", "run_id"} and "data" in found:
            return found.get("data")
        return found

    async def emit(self, name: str, payload: dict[str, Any]) -> None:
        await self.platform.events.emit(self.env, name, payload, actor=self.auth.get("user_id"))

    async def http_request(self, method: str, url: str, *, headers: dict[str, str] | None = None, json: Any = None, timeout: float = 30.0, retries: int = 0) -> dict[str, Any]:
        return await request_with_retries(
            self.platform.http, method, url, headers=headers, json_body=json, timeout=timeout, retries=retries, allow_hosts=allow_hosts(self.platform)
        )


def allow_hosts(n: Nesto) -> list[str]:
    return [h.strip() for h in n.settings.outbound_allow_hosts.split(",") if h.strip()]


def public_record(resource: ResourceDef, row: dict[str, Any] | None) -> dict[str, Any] | None:
    """A row as the table's own API shows it: without write-only columns."""
    if row is None:
        return None
    hidden = {f.get("name") for f in resource.fields_ if f.get("write_only")}
    return {k: v for k, v in row.items() if k not in hidden}
