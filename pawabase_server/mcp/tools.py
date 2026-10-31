"""The tools AI clients get, and how each one maps to the management API.

Every tool is one call to ``/platform/v1`` through an in-process
:class:`~pawabase_server.core.clients.ServiceClient`. Nothing here talks to
the database or re-implements validation: a bad definition comes back as the
same 422 Studio would get, and every change lands in the audit log.
"""

from __future__ import annotations

from typing import Any

from pawabase_server.core.clients import ServiceClient, ServiceError
from pawabase_server.mcp.protocol import ToolError

ENV = {
    "env": {
        "type": "string",
        "description": "Environment name. Defaults to the API key's environment, or 'development' for a local stdio session.",
    }
}
NAME = {"name": {"type": "string", "description": "The resource's API name, e.g. 'posts'."}}
ID = {"id": {"type": "string", "description": "The record's primary key."}}
FIELDS = {
    "fields": {
        "type": "array",
        "items": {"type": "object"},
        "description": "Column definitions: [{name, type, required, ...}]. Types include string, text, integer, number, boolean, datetime, uuid, ulid, array, object.",
    }
}
DEFINITION = {
    "definition": {
        "type": "object",
        "description": "The full resource definition, as get_resource returns it: fields, operations, relations, and so on.",
    }
}


def _schema(properties: dict[str, Any], required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


class Tool:
    def __init__(self, name: str, description: str, schema: dict[str, Any], run: Any):
        self.name = name
        self.description = description
        self.inputSchema = schema
        self.run = run

    def view(self) -> dict[str, Any]:
        readonly = self.name.startswith(("list_", "get_", "describe_"))
        destructive = self.name.startswith(("delete_", "revoke_")) or self.name in {
            "manage_definition",
            "request_platform",
            "run_sql",
        }
        return {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.inputSchema,
            "annotations": {
                "readOnlyHint": readonly,
                "destructiveHint": destructive if not readonly else False,
                "openWorldHint": False,
            },
        }


TOOLS: list[Tool] = []


def tool(
    name: str, description: str, properties: dict[str, Any], required: list[str] | None = None
):
    def register(run: Any) -> Any:
        TOOLS.append(Tool(name, description, _schema(properties, required), run))
        return run

    return register


# ── environments and definitions ─────────────────────────────────────────────


@tool(
    "list_environments", "List this installation's environments (development, production, …).", {}
)
async def list_environments(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get("/envs")


@tool("list_resources", "List the environment's resources (tables) and their definitions.", {**ENV})
async def list_resources(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/resources")


@tool(
    "get_resource",
    "Get one resource's full definition, including operations and search settings.",
    {**ENV, **NAME},
    ["name"],
)
async def get_resource(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/resources/{args['name']}")


@tool(
    "create_resource",
    "Create a resource (a table and its generated API). Validated on save; run migrate_resource next to create the table.",
    {
        **ENV,
        "name": NAME["name"],
        **FIELDS,
        "operations": {
            "type": "object",
            "description": "Which of list/get/create/update/delete are exposed, each {enabled, policy}; list also takes search: {fields}.",
        },
        "definition": DEFINITION["definition"],
    },
    ["name"],
)
async def create_resource(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    body = args.get("definition") or {
        key: value for key, value in args.items() if key not in ("definition", "env")
    }
    return await client.post(f"/envs/{env}/resources", json=body)


@tool(
    "update_resource",
    "Replace a resource's definition. Columns are never dropped or retyped automatically; check get_schema_changes afterwards.",
    {**ENV, **NAME, "definition": DEFINITION["definition"]},
    ["name", "definition"],
)
async def update_resource(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.put(f"/envs/{env}/resources/{args['name']}", json=args["definition"])


@tool(
    "delete_resource",
    "Delete a resource definition. Its table and records are not dropped.",
    {**ENV, **NAME},
    ["name"],
)
async def delete_resource(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.delete(f"/envs/{env}/resources/{args['name']}")


@tool(
    "migrate_resource",
    "Apply a resource's safe schema changes: create its table or add new columns. Returns the SQL statements run.",
    {**ENV, **NAME},
    ["name"],
)
async def migrate_resource(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(f"/envs/{env}/resources/{args['name']}/migrate")


@tool(
    "get_schema_changes",
    "Preview the SQL a resource's definition needs, with each change marked safe or unsafe.",
    {**ENV, **NAME},
    ["name"],
)
async def get_schema_changes(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/resources/{args['name']}/schema")


# ── records ──────────────────────────────────────────────────────────────────


@tool(
    "list_records",
    "Browse a resource's records with pagination, sorting, filtering and full-text search (q, once search fields are configured).",
    {
        **ENV,
        **NAME,
        "page": {"type": "integer", "minimum": 1, "default": 1},
        "per_page": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
        "sort": {
            "type": "string",
            "description": "Comma-separated fields; prefix with - for descending.",
        },
        "q": {
            "type": "string",
            "description": "Full-text search over the resource's configured search fields.",
        },
        "filters": {
            "type": "object",
            "description": "Column filters as {column: 'operator.value'}, e.g. {status: 'eq.live', views: 'gte.10'}. Operators: eq, neq, gt, gte, lt, lte, like, ilike, in, nin, is, isnot.",
        },
    },
    ["name"],
)
async def list_records(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    params = {
        "page": args.get("page", 1),
        "per_page": args.get("per_page", 50),
        "sort": args.get("sort"),
        "q": args.get("q"),
        **{f"filter[{column}]": value for column, value in (args.get("filters") or {}).items()},
    }
    return await client.get(f"/envs/{env}/resources/{args['name']}/records", params=params)


@tool(
    "create_record",
    "Insert a record. Validated against the resource's fields; events and realtime fire as usual.",
    {**ENV, **NAME, "data": {"type": "object", "description": "The record's field values."}},
    ["name", "data"],
)
async def create_record(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(f"/envs/{env}/resources/{args['name']}/records", json=args["data"])


@tool(
    "update_record",
    "Patch one record by primary key.",
    {**ENV, **NAME, **ID, "data": {"type": "object"}},
    ["name", "id", "data"],
)
async def update_record(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.patch(
        f"/envs/{env}/resources/{args['name']}/records/{args['id']}", json=args["data"]
    )


@tool("delete_record", "Delete one record by primary key.", {**ENV, **NAME, **ID}, ["name", "id"])
async def delete_record(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.delete(f"/envs/{env}/resources/{args['name']}/records/{args['id']}")


# ── database and SQL ─────────────────────────────────────────────────────────


@tool("list_tables", "List the environment database's tables, managed or not.", {**ENV})
async def list_tables(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/database")


@tool(
    "describe_table",
    "Describe a table's columns, keys, indexes and row count.",
    {**ENV, "table": {"type": "string"}},
    ["table"],
)
async def describe_table(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/database/tables/{args['table']}")


@tool(
    "run_sql",
    "Run SQL against the environment's database. Read-only unless allow_write is set; prefer record tools for writes so side effects fire.",
    {
        **ENV,
        "sql": {"type": "string"},
        "params": {
            "type": "array",
            "items": {},
            "description": "Bound parameter values, positional.",
        },
        "allow_write": {"type": "boolean", "default": False},
    },
    ["sql"],
)
async def run_sql(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(
        f"/envs/{env}/database/query",
        json={
            "sql": args["sql"],
            "params": args.get("params") or [],
            "allow_write": bool(args.get("allow_write")),
        },
    )


# ── the rest of the environment ──────────────────────────────────────────────


@tool(
    "create_environment",
    "Create an environment and its first API keys, optionally copying another environment's definitions. Trusted local stdio sessions only.",
    {
        "name": {"type": "string", "description": "New environment name, e.g. 'staging'."},
        "copy_from": {"type": "string", "description": "Optional source environment."},
    },
    ["name"],
)
async def create_environment(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post("/envs", json=args)


@tool(
    "update_environment",
    "Update an environment's infrastructure, authentication or settings. Sections are merged with their current values.",
    {
        **ENV,
        "infra": {"type": "object"},
        "auth": {"type": "object"},
        "settings": {"type": "object"},
        "is_default": {"type": "boolean"},
    },
)
async def update_environment(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.patch(
        f"/envs/{env}", json={key: value for key, value in args.items() if key != "env"}
    )


@tool(
    "delete_environment",
    "Queue deletion of an environment, its data and its resources. This cannot be undone.",
    {**ENV},
)
async def delete_environment(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.delete(f"/envs/{env}")


@tool(
    "manage_definition",
    "List, get, create, replace or delete any declarative platform definition. Use get/list before replace. Resources have dedicated migration tools.",
    {
        **ENV,
        "kind": {
            "type": "string",
            "enum": [
                "schemas",
                "transformers",
                "policies",
                "resources",
                "routes",
                "flows",
                "buckets",
                "mail-templates",
                "subscriptions",
                "webhooks",
                "inbound-hooks",
                "schedules",
            ],
        },
        "action": {"type": "string", "enum": ["list", "get", "create", "update", "delete"]},
        "key": {"type": "string", "description": "Definition name, slug or id, as appropriate."},
        "definition": {"type": "object", "description": "Required for create and update."},
    },
    ["kind", "action"],
)
async def manage_definition(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    action = args["action"]
    base = f"/envs/{env}/{args['kind']}"
    key = args.get("key")
    if action in ("get", "update", "delete") and not key:
        raise ToolError(f"{action} needs key")
    if action in ("create", "update") and not isinstance(args.get("definition"), dict):
        raise ToolError(f"{action} needs a definition object")
    path = f"{base}/{key}" if action in ("get", "update", "delete") else base
    method = {"list": "GET", "get": "GET", "create": "POST", "update": "PUT", "delete": "DELETE"}[
        action
    ]
    return await client.request(method, path, json=args.get("definition"))


@tool(
    "run_flow",
    "Run a flow immediately and return its status, output and execution trace.",
    {
        **ENV,
        **NAME,
        "input": {"description": "Input passed to the flow trigger; any JSON value."},
        "entry": {"type": "string", "description": "Optional trigger node to start from."},
        "as_user": {
            "type": "object",
            "description": "Optional authentication context to simulate.",
        },
    },
    ["name"],
)
async def run_flow(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(
        f"/envs/{env}/flows/{args['name']}/run",
        json={key: value for key, value in args.items() if key in ("input", "entry", "as_user")},
    )


@tool("list_flows", "List the environment's flows (automation graphs).", {**ENV})
async def list_flows(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/flows")


@tool("list_policies", "List the environment's named authorization policies.", {**ENV})
async def list_policies(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/policies")


@tool(
    "list_users",
    "List or search the application's users in this environment.",
    {
        **ENV,
        "search": {"type": "string", "description": "Match email, username or name."},
        "status": {
            "type": "string",
            "enum": ["disabled", "unverified", "locked", "mfa", "no_mfa"],
        },
        "limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
        "offset": {"type": "integer", "minimum": 0, "default": 0},
    },
)
async def list_users(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(
        f"/envs/{env}/auth/users",
        params={
            "search": args.get("search"),
            "status": args.get("status"),
            "limit": args.get("limit", 50),
            "offset": args.get("offset", 0),
        },
    )


@tool(
    "import_records",
    "Bulk insert or upsert up to 2,000 records, with dry-run validation and optional events.",
    {
        **ENV,
        **NAME,
        "rows": {"type": "array", "items": {"type": "object"}},
        "mode": {"type": "string", "enum": ["insert", "upsert"], "default": "insert"},
        "dry_run": {"type": "boolean", "default": False},
        "emit_events": {"type": "boolean", "default": False},
    },
    ["name", "rows"],
)
async def import_records(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(
        f"/envs/{env}/resources/{args['name']}/import",
        json={key: value for key, value in args.items() if key not in ("env", "name")},
    )


@tool(
    "create_api_key",
    "Create an API key. The plaintext key is returned only once; store it securely.",
    {
        **ENV,
        "name": {"type": "string"},
        "role": {"type": "string", "enum": ["publishable", "secret"], "default": "publishable"},
        "scopes": {"type": "array", "items": {"type": "string"}},
        "expires_at": {"type": "string", "description": "Optional ISO-8601 expiry."},
        "allowed_ips": {"type": "array", "items": {"type": "string"}},
        "allowed_routes": {"type": "array", "items": {"type": "string"}},
    },
    ["name"],
)
async def create_api_key(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(
        f"/envs/{env}/keys", json={key: value for key, value in args.items() if key != "env"}
    )


@tool(
    "revoke_api_key",
    "Immediately revoke an API key. Connected clients using it will lose access.",
    {**ENV, "key_id": {"type": "string"}},
    ["key_id"],
)
async def revoke_api_key(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(f"/envs/{env}/keys/{args['key_id']}/revoke")


@tool(
    "request_platform",
    "Advanced escape hatch for any management endpoint, including secrets, code, jobs, logs, backups and observability. Use '/envs/{env}/...' to target the selected environment. Prefer a typed tool when one exists.",
    {
        **ENV,
        "method": {"type": "string", "enum": ["GET", "POST", "PUT", "PATCH", "DELETE"]},
        "path": {
            "type": "string",
            "description": "Path relative to /platform/v1, starting with '/'. Use the literal '{env}' placeholder for the selected environment.",
        },
        "params": {"type": "object", "description": "Query-string values."},
        "body": {"description": "Optional JSON request body; any JSON value."},
    },
    ["method", "path"],
)
async def request_platform(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    path = args["path"].replace("{env}", env)
    if (
        not path.startswith("/")
        or path.startswith("//")
        or any(character in path for character in ("?", "#", "%", "\\"))
    ):
        raise ToolError("path must be an unencoded path with no query string or fragment")
    if any(part in ("", ".", "..") for part in path.split("/")[1:]):
        raise ToolError("path must not contain empty, '.' or '..' segments")
    return await client.request(
        args["method"], path, params=args.get("params"), json=args.get("body")
    )


BY_NAME = {item.name: item for item in TOOLS}


def tool_views() -> list[dict[str, Any]]:
    return [item.view() for item in TOOLS]


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}
_PATH_ARGUMENTS = {"env", "id", "key", "key_id", "table"}


def validate_arguments(item: Tool, arguments: dict[str, Any]) -> None:
    required = item.inputSchema["required"]
    if missing := [name for name in required if name not in arguments]:
        raise ToolError(f"missing required argument(s): {', '.join(missing)}")
    if unknown := set(arguments) - set(item.inputSchema["properties"]):
        raise ToolError(f"unknown argument(s): {', '.join(sorted(unknown))}")
    for name, value in arguments.items():
        expected = item.inputSchema["properties"][name]
        kind = expected.get("type")
        if kind == "integer":
            valid = isinstance(value, int) and not isinstance(value, bool)
        else:
            valid = isinstance(value, _TYPES[kind]) if kind in _TYPES else True
        if not valid:
            raise ToolError(f"argument {name!r} must be {kind}")
        if "enum" in expected and value not in expected["enum"]:
            raise ToolError(f"argument {name!r} must be one of {expected['enum']}")
        is_path = name in _PATH_ARGUMENTS or (
            name == "name" and item.name not in {"create_api_key", "create_environment"}
        )
        if (
            is_path
            and isinstance(value, str)
            and (value in (".", "..") or any(c in value for c in ("/", "\\", "?", "#", "%")))
        ):
            raise ToolError(f"argument {name!r} is not a safe path value")


async def call_tool(
    client: ServiceClient, default_env: str, name: str, arguments: dict[str, Any]
) -> Any:
    """Run one tool; unknown names raise ``KeyError`` for the protocol layer."""
    item = BY_NAME[name]
    validate_arguments(item, arguments)
    env = arguments.get("env") or default_env
    try:
        return await item.run(client, env, arguments)
    except ServiceError as exc:
        raise ToolError(f"the management API refused the call ({exc.status}): {exc}") from exc
