"""A table's tools: find, open, add, change and delete records.

Everything but the rules follows the REST API's write path, so events, webhooks and vectors happen the same way. When the agent runs as
its caller, each tool answers to the table's own policies, so an agent can never show someone a row they couldn't read themselves.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError
from pydantic_ai.tools import Tool
from rows import DataUnavailable

from mindr.agents.tools.base import Caller, Context, Offer, approval, tool
from mindr.connections.reach import ToolFailure
from mindr.gateway import embedding
from mindr.platform.presentation import present_record
from mindr.platform.schemas import compile_model
from mindr.platform.services import ServiceError, segment

TABLE_ACTIONS = ("list", "get", "create", "update", "delete")
TABLE_WRITES = {"create", "update", "delete"}
MAX_ROWS = 50
_JSON_TYPES = {
    "string": "string",
    "text": "string",
    "email": "string",
    "url": "string",
    "uuid": "string",
    "ulid": "string",
    "date": "string",
    "datetime": "string",
    "ref": "string",
    "integer": "integer",
    "number": "number",
    "boolean": "boolean",
    "object": "object",
    "json": "object",
    "array": "array",
}


def operation_settings(resource: Any, operation: str) -> dict[str, Any] | None:
    settings = (resource.operations or {}).get(operation)
    if not settings or not settings.get("enabled"):
        return None
    return settings


def _properties(spec: Any, *, writing: bool) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in spec.fields:
        name, kind = item.get("name"), item.get("type", "string")
        if not name or kind == "vector" or (not writing and item.get("write_only")):
            continue
        out[name] = {
            "type": _JSON_TYPES.get(kind, "string"),
            **({"description": item["description"]} if item.get("description") else {}),
        }
    return out


class Table:
    """One resource's tools. The records are tablo's: they are written through its REST API with mindr's secret key, so events,
    webhooks, vectors and quotas happen the same way, and this class holds them to the caller's policies first, as before."""

    def __init__(self, platform: Any, state: Any, tables: Any, resource: Any, caller: Caller) -> None:
        self.platform = platform
        self.state = state
        self.tables = tables
        self.resource = resource
        self.caller = caller
        self.name = resource.name
        self.spec = tables.specs[resource.name]

    async def _api(self, method: str, path: str = "", *, missing: Any = None, **kwargs: Any) -> Any:
        data = self.platform.data
        env, name = self.state.env_name, self.name
        try:
            if data is not None:
                record_id = path[1:] if path.startswith("/") else None
                if method == "GET" and not record_id:
                    params = kwargs.get("params") or {}
                    filters = {}
                    for key, value in params.items():
                        if str(key).startswith("filter[") and str(key).endswith("]"):
                            field, raw = key[7:-1], str(value)
                            if raw == "is.null":
                                continue
                            filters[field] = raw[3:] if raw.startswith("eq.") else raw
                    found = await data.list(env, name, filters=filters, sort=params.get("sort"), limit=int(params.get("per_page") or 20))
                    if any(str(v) == "is.null" for k, v in params.items() if str(k).startswith("filter[")):
                        field = next(k[7:-1] for k, v in params.items() if str(k).startswith("filter[") and str(v) == "is.null")
                        found["data"] = [row for row in found["data"] if row.get(field) is None]
                        found["total"] = len(found["data"])
                    return found
                if method == "GET":
                    row = await data.get(env, name, record_id)
                    if row is None:
                        raise ToolFailure(missing or f"no {name} record {record_id!r}")
                    return row
                if method == "POST":
                    return await data.create(env, name, dict(kwargs.get("json") or {}))
                if method in ("PATCH", "PUT"):
                    row = await data.update(env, name, record_id, dict(kwargs.get("json") or {}))
                    if row is None:
                        raise ToolFailure(missing or f"no {name} record {record_id!r}")
                    return row
                if method == "DELETE":
                    await data.delete(env, name, record_id)
                    return {}
            url = f"/rest/v1/{segment(name)}" + path
            return await self.platform.services.request(method, url, env=env, token=self.caller.token, service="tablo", **kwargs)
        except DataUnavailable as error:
            raise ToolFailure(str(error)) from error
        except ServiceError as error:
            if error.status == 404 and missing is not None:
                raise ToolFailure(missing) from error
            raise ToolFailure(error.message) from error

    async def _row(self, record_id: Any) -> dict[str, Any]:
        return await self._api("GET", f"/{segment(record_id)}", missing=f"no {self.name} record {record_id!r}")

    def _context(self, *, record: Any = None, input: Any = None) -> dict[str, Any]:
        return self.caller.context(self.state.env_name, record=record, input=input)

    def _policy(self, action: str) -> Any:
        settings = operation_settings(self.resource, action)
        return (settings or {}).get("policy") or "service"

    async def _plan(self, action: str) -> Any:
        if self.caller.is_service:
            return None
        plan = self.state.engine.plan(self._policy(action), self._context())
        if not plan.allowed:
            raise ToolFailure(f"the person asking may not {action} {self.name}")
        return plan

    async def _check(self, action: str, record: Any, data: Any = None) -> None:
        if self.caller.is_service:
            return
        decision = await self.state.engine.check(
            self._policy(action), self._context(record=record, input=data)
        )
        if not decision:
            raise ToolFailure(f"the person asking may not {action} this record")

    async def _show(self, data: Any) -> Any:
        rows = data if isinstance(data, list) else [data]
        embedding.strip(rows, self.spec)
        return await present_record(self.tables, self.resource, data, self._context())

    def _clean(self, data: Any, mode: str) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ToolFailure("data must be an object of field values")
        model = compile_model(
            f"{self.name}_{mode}", self.spec.fields, mode=mode, registry=self.tables.compiled_schemas
        )
        try:
            parsed = model(**data)
        except ValidationError as error:
            first = error.errors()[0]
            raise ToolFailure(
                f"{'.'.join(str(p) for p in first['loc'])}: {first['msg']}"
            ) from error
        if mode == "update":
            return parsed.model_dump(exclude_unset=True, mode="json")
        full = parsed.model_dump(mode="json")
        return {k: v for k, v in full.items() if k in parsed.model_fields_set or v is not None}

    async def list(self, **args: Any) -> Any:
        plan = await self._plan("list")
        params: dict[str, Any] = {}
        hidden = (
            {n for n, f in self.spec.field_map.items() if f.get("write_only")}
            if not self.caller.is_service
            else set()
        )
        for column, value in (args.get("filters") or {}).items():
            if column not in self.spec.field_map or column in hidden:
                raise ToolFailure(f"{self.name} has no field {column!r} to filter on")
            params[f"filter[{column}]"] = f"eq.{value}"
        if plan is not None:
            params.update({f"filter[{c}]": f"eq.{v}" for c, v in plan.filters.items()})
        settings = operation_settings(self.resource, "list") or {}
        search_fields = (settings.get("search") or {}).get("fields") or ()
        params |= {
            "per_page": max(1, min(int(args.get("limit") or 20), MAX_ROWS)),
            "sort": args.get("sort") or None,
            "q": (args.get("search") or None) if search_fields else None,
        }
        page = await self._api("GET", params=params)
        rows, total = page.get("data") or [], page.get("total")
        if plan is not None and plan.residual is not None:
            rows = [
                r
                for r in rows
                if await self.state.engine.row_allowed(plan, {**self._context(), "record": r})
            ]
        return {"data": await self._show(rows), "total": total}

    async def get(self, **args: Any) -> Any:
        row = await self._row(args.get("id"))
        await self._check("get", row)
        return await self._show(row)

    async def create(self, **args: Any) -> Any:
        data = self._clean(args.get("data"), "create")
        if self.resource.owner_field:
            if self.caller.user_id:
                data[self.resource.owner_field] = self.caller.user_id
            elif not self.caller.is_service:
                raise ToolFailure("creating this needs someone signed in")
        await self._check("create", data, data)
        return await self._show(await self._api("POST", json=data))

    async def update(self, **args: Any) -> Any:
        data = self._clean(args.get("data"), "update")
        if self.resource.owner_field:
            data.pop(self.resource.owner_field, None)
        existing = await self._row(args.get("id"))
        await self._check("update", existing, data)
        return await self._show(await self._api("PATCH", f"/{segment(args.get('id'))}", json=data))

    async def delete(self, **args: Any) -> Any:
        existing = await self._row(args.get("id"))
        await self._check("delete", existing)
        await self._api("DELETE", f"/{segment(args.get('id'))}")
        return {"deleted": args.get("id")}

    def tools(self, spec: dict[str, Any]) -> list[Tool[Any]]:
        fields = _properties(self.spec, writing=True)
        about = spec.get("description") or self.resource.description or f"the {self.name} table"
        id_arg = {"id": {"type": "string", "description": "The record's id."}}
        shapes: dict[str, tuple[str, dict[str, Any], Any]] = {
            "list": (
                f"Find records in {about}.",
                {
                    "type": "object",
                    "properties": {
                        "filters": {
                            "type": "object",
                            "description": f"Exact matches, by field: {', '.join(_properties(self.spec, writing=False))}.",
                        },
                        "sort": {
                            "type": "string",
                            "description": "A field to sort by, with - in front for descending.",
                        },
                        "search": {"type": "string", "description": "Words to look for."},
                        "limit": {"type": "integer", "maximum": MAX_ROWS},
                    },
                },
                self.list,
            ),
            "get": (
                f"Get one record from {about}.",
                {"type": "object", "properties": id_arg, "required": ["id"]},
                self.get,
            ),
            "create": (
                f"Add a record to {about}.",
                {
                    "type": "object",
                    "properties": {"data": {"type": "object", "properties": fields}},
                    "required": ["data"],
                },
                self.create,
            ),
            "update": (
                f"Change a record in {about}. Send only the fields that change.",
                {
                    "type": "object",
                    "properties": {**id_arg, "data": {"type": "object", "properties": fields}},
                    "required": ["id", "data"],
                },
                self.update,
            ),
            "delete": (
                f"Delete a record from {about}. This can't be undone.",
                {"type": "object", "properties": id_arg, "required": ["id"]},
                self.delete,
            ),
        }
        out = []
        for action in spec.get("actions") or ["list", "get"]:
            if action in shapes:
                description, parameters, run = shapes[action]
                writes = action in TABLE_WRITES
                out.append(
                    tool(
                        f"{self.name}_{action}",
                        description,
                        parameters,
                        run,
                        writes=writes,
                        approval=approval(spec, writes),
                    )
                )
        return out


async def add(ctx: Context, spec: dict[str, Any], offer: Offer) -> None:
    tables = await ctx.state.tables()
    resource = tables.resources.get(spec.get("resource"))
    if resource is None:
        raise ToolFailure(f"no table {spec.get('resource')!r}")
    offer.functions += Table(ctx.platform, ctx.state, tables, resource, ctx.caller).tools(spec)
