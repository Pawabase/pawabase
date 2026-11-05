"""A table's tools: find, open, add, change and delete records.

Everything but the rules follows the REST API's write path, so events, webhooks and vectors happen the same way. When the agent runs as
its caller, each tool answers to the table's own policies, so an agent can never show someone a row they couldn't read themselves.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError
from pydantic_ai.tools import Tool

from pawabase_server.ai import embedding
from pawabase_server.ai.agents.connections import ToolFailure
from pawabase_server.ai.agents.tools.base import Caller, Context, Offer, approval, tool
from pawabase_server.compiler.resources import operation_settings
from pawabase_server.core.schemas import compile_model
from pawabase_server.data.presentation import present_record
from pawabase_server.data.resources import after_write
from pawabase_server.data.store import Filter, parse_sort
from pawabase_server.projects import quotas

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
    """One resource's tools. Everything but the rules follows the REST API's write path, so events, webhooks and vectors happen the same way."""

    def __init__(self, platform: Any, state: Any, resource: Any, caller: Caller) -> None:
        self.platform = platform
        self.state = state
        self.resource = resource
        self.caller = caller
        self.name = resource.name
        self.spec = state.specs[resource.name]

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
        return await present_record(self.state, self.resource, data, self._context())

    def _clean(self, data: Any, mode: str) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ToolFailure("data must be an object of field values")
        model = compile_model(
            f"{self.name}_{mode}", self.spec.fields, mode=mode, registry=self.state.compiled_schemas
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
        store = await self.state.store(self.name)
        filters = []
        hidden = (
            {n for n, f in self.spec.field_map.items() if f.get("write_only")}
            if not self.caller.is_service
            else set()
        )
        for column, value in (args.get("filters") or {}).items():
            if column not in self.spec.field_map or column in hidden:
                raise ToolFailure(f"{self.name} has no field {column!r} to filter on")
            filters.append(Filter(column, "eq", value))
        if plan is not None:
            filters += [Filter(c, "eq", v) for c, v in plan.filters.items()]
        settings = operation_settings(self.resource, "list") or {}
        search_fields = (settings.get("search") or {}).get("fields") or ()
        rows, total = await store.list(
            filters=filters,
            sort=parse_sort(args.get("sort"), self.spec),
            limit=max(1, min(int(args.get("limit") or 20), MAX_ROWS)),
            search=(args.get("search") or None) if search_fields else None,
            search_fields=search_fields,
        )
        if plan is not None and plan.residual is not None:
            rows = [
                r
                for r in rows
                if await self.state.engine.row_allowed(plan, {**self._context(), "record": r})
            ]
        return {"data": await self._show(rows), "total": total}

    async def get(self, **args: Any) -> Any:
        store = await self.state.store(self.name)
        row = await store.get(args.get("id"))
        if row is None:
            raise ToolFailure(f"no {self.name} record {args.get('id')!r}")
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
        await quotas.check_database(self.state)
        await embedding.fill(self.platform, self.state.env_name, self.spec, data)
        store = await self.state.store(self.name)
        record = await store.create(data)
        await after_write(
            self.platform,
            self.state,
            self.name,
            "created",
            record,
            actor=self.caller.user_id or None,
        )
        return await self._show(record)

    async def update(self, **args: Any) -> Any:
        data = self._clean(args.get("data"), "update")
        if self.resource.owner_field:
            data.pop(self.resource.owner_field, None)
        store = await self.state.store(self.name)
        existing = await store.get(args.get("id"))
        if existing is None:
            raise ToolFailure(f"no {self.name} record {args.get('id')!r}")
        await self._check("update", existing, data)
        await embedding.fill(self.platform, self.state.env_name, self.spec, data, existing=existing)
        record = await store.update(args.get("id"), data)
        await after_write(
            self.platform,
            self.state,
            self.name,
            "updated",
            record,
            actor=self.caller.user_id or None,
        )
        return await self._show(record)

    async def delete(self, **args: Any) -> Any:
        store = await self.state.store(self.name)
        existing = await store.get(args.get("id"))
        if existing is None:
            raise ToolFailure(f"no {self.name} record {args.get('id')!r}")
        await self._check("delete", existing)
        await store.delete(args.get("id"))
        await after_write(
            self.platform,
            self.state,
            self.name,
            "deleted",
            existing,
            actor=self.caller.user_id or None,
        )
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
    resource = ctx.state.resources.get(spec.get("resource"))
    if resource is None:
        raise ToolFailure(f"no table {spec.get('resource')!r}")
    offer.functions += Table(ctx.platform, ctx.state, resource, ctx.caller).tools(spec)
