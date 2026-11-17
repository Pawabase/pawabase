"""The tools AI clients get, and how each one maps to the management API.

Every tool is one call to ``/platform/v1`` through an in-process
:class:`~pawabase_server.core.clients.ServiceClient`. Nothing here talks to
the database or re-implements validation: a bad definition comes back as the
same 422 Studio would get, and every change lands in the audit log.
"""

from __future__ import annotations

import re
from typing import Any

from pawabase_server.core.clients import ServiceClient, ServiceError
from pawabase_server.edge import scopes as key_scopes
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


CONFIRM = {
    "confirm": {
        "type": "string",
        "description": "Required when the call can't be undone: repeat the value the error message asks for, after checking with the user.",
    }
}


class Tool:
    """One tool: its schema, how it runs, what it may change, and the management call that decides who may use it.

    ``probe`` is that call, ``(method, path)`` relative to ``/platform/v1`` with ``{placeholders}``: a key with scopes sees and runs
    the tool only when its scopes cover the probe (every call the tool makes is checked again when it runs). A tool without a probe
    is for unrestricted keys only. ``confirm`` returns the value a call must repeat in ``confirm`` before it runs, or ``None``.
    """

    def __init__(
        self,
        name: str,
        description: str,
        schema: dict[str, Any],
        run: Any,
        *,
        title: str | None = None,
        probe: tuple[str, str] | None = None,
        read_only: bool | None = None,
        destructive: bool | None = None,
        idempotent: bool | None = None,
        open_world: bool = False,
        confirm: Any = None,
    ):
        self.name = name
        self.description = description
        self.inputSchema = schema
        self.run = run
        self.title = title or name.replace("_", " ").capitalize()
        self.probe = probe
        #: Several calls, any of which makes the tool worth showing: each call it makes is still checked on its own.
        self.probes: list[tuple[str, str]] = []
        self.read_only = (
            read_only
            if read_only is not None
            else name.startswith(("list_", "get_", "describe_", "search_"))
        )
        self.destructive = (
            destructive
            if destructive is not None
            else not self.read_only
            and (
                name.startswith(("delete_", "revoke_"))
                or name in {"manage_definition", "request_platform", "run_sql"}
            )
        )
        self.idempotent = idempotent if idempotent is not None else self.read_only
        self.open_world = open_world
        self.set_confirm(confirm)

    def set_confirm(self, confirm: Any) -> None:
        self.confirm = confirm
        if confirm is not None:
            self.inputSchema["properties"].update(CONFIRM)

    def view(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.inputSchema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive,
                "idempotentHint": self.idempotent,
                "openWorldHint": self.open_world,
            },
        }


TOOLS: list[Tool] = []


def tool(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str] | None = None,
    **options: Any,
):
    def register(run: Any) -> Any:
        TOOLS.append(Tool(name, description, _schema(dict(properties), required), run, **options))
        return run

    return register


# ── environments and definitions ─────────────────────────────────────────────


@tool(
    "list_environments",
    "List the environments this connection can see: the API key's own environment (every one for a local operator session).",
    {},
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
    "Run SQL against the environment's database. Read-only unless allow_write is set; prefer record tools for writes so side effects fire. CREATE and ALTER are refused: change tables with the resource tools.",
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
                "agents",
                "knowledge-bases",
                "connections",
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


# ── the environment at a glance ──────────────────────────────────────────────

LIMIT = {"limit": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50}}


@tool(
    "get_overview",
    "The environment at a glance: what it holds, how it's doing and what happened lately. A good first call.",
    {**ENV},
    probe=("GET", "/envs/{env}/overview"),
)
async def get_overview(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/overview")


@tool(
    "get_advice",
    "The advisor's findings for this environment, each with what to change: missing indexes, wide-open access, unused definitions.",
    {**ENV},
    probe=("GET", "/envs/{env}/advisor"),
)
async def get_advice(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/advisor")


@tool(
    "get_api_document",
    "The environment's generated OpenAPI document: every endpoint its tables and routes serve.",
    {**ENV},
    probe=("GET", "/envs/{env}/openapi"),
)
async def get_api_document(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/openapi")


@tool(
    "list_routes",
    "List the environment's custom routes and what each one runs.",
    {**ENV},
    probe=("GET", "/envs/{env}/routes"),
)
async def list_routes(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/routes")


@tool(
    "list_roles",
    "List the app's roles and the permissions each one grants.",
    {**ENV},
    probe=("GET", "/envs/{env}/auth/roles"),
)
async def list_roles(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/auth/roles")


@tool(
    "list_api_keys",
    "List the environment's API keys with their roles, scopes and limits. Key values are never shown.",
    {**ENV},
    probe=("GET", "/envs/{env}/keys"),
)
async def list_api_keys(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/keys")


# ── flows, runs, schedules and jobs ──────────────────────────────────────────


@tool(
    "get_flow",
    "Get one flow: its trigger, steps and how they connect.",
    {**ENV, "name": {"type": "string", "description": "The flow's name."}},
    ["name"],
    probe=("GET", "/envs/{env}/flows/{name}"),
)
async def get_flow(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/flows/{args['name']}")


@tool(
    "list_flow_runs",
    "Recent flow runs, newest first: which flow, how it ended and how long it took.",
    {
        **ENV,
        "flow": {"type": "string", "description": "Only this flow's runs."},
        "status": {
            "type": "string",
            "description": "Only runs that ended this way, e.g. 'failed'.",
        },
    },
    probe=("GET", "/envs/{env}/flow-runs"),
)
async def list_flow_runs(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(
        f"/envs/{env}/flow-runs", params={"flow": args.get("flow"), "status": args.get("status")}
    )


@tool(
    "get_flow_run",
    "One flow run with its full trace: each step's input, output and error. Use it to find why a run failed.",
    {**ENV, "run_id": {"type": "string"}},
    ["run_id"],
    probe=("GET", "/envs/{env}/flow-runs/{run_id}"),
)
async def get_flow_run(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/flow-runs/{args['run_id']}")


@tool(
    "list_schedules",
    "List the environment's schedules: what runs, and when.",
    {**ENV},
    probe=("GET", "/envs/{env}/schedules"),
)
async def list_schedules(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/schedules")


@tool(
    "run_schedule",
    "Fire a schedule now, outside its timetable.",
    {**ENV, "name": {"type": "string", "description": "The schedule's name."}},
    ["name"],
    probe=("POST", "/envs/{env}/schedules/{name}/run"),
)
async def run_schedule(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(f"/envs/{env}/schedules/{args['name']}/run")


@tool(
    "list_jobs",
    "Background jobs, newest first, with their state and attempts.",
    {**ENV},
    probe=("GET", "/envs/{env}/jobs"),
)
async def list_jobs(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/jobs")


@tool(
    "list_failed_jobs",
    "Jobs that ran out of retries, with the error each one ended on.",
    {**ENV},
    probe=("GET", "/envs/{env}/failed-jobs"),
)
async def list_failed_jobs(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/failed-jobs")


@tool(
    "retry_job",
    "Queue a job again from its record.",
    {**ENV, "job_id": {"type": "string"}},
    ["job_id"],
    probe=("POST", "/envs/{env}/jobs/{job_id}/retry"),
)
async def retry_job(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(f"/envs/{env}/jobs/{args['job_id']}/retry")


# ── storage ──────────────────────────────────────────────────────────────────

BUCKET = {"bucket": {"type": "string", "description": "The bucket's name."}}


@tool(
    "list_buckets",
    "List the environment's storage buckets and their access settings.",
    {**ENV},
    probe=("GET", "/envs/{env}/buckets"),
)
async def list_buckets(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/buckets")


@tool(
    "create_bucket",
    "Create a storage bucket. Private unless public is set; limit what it accepts with accepts (content types) and max_bytes.",
    {
        **ENV,
        "name": {"type": "string", "description": "Lowercase name, e.g. 'avatars'."},
        "description": {"type": "string"},
        "public": {"type": "boolean", "default": False},
        "accepts": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Allowed content types, e.g. ['image/*'].",
        },
        "max_bytes": {"type": "integer", "minimum": 1},
    },
    ["name"],
    probe=("POST", "/envs/{env}/buckets"),
)
async def create_bucket(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(
        f"/envs/{env}/buckets", json={key: value for key, value in args.items() if key != "env"}
    )


@tool(
    "list_objects",
    "List the files in a bucket, optionally under a folder prefix.",
    {
        **ENV,
        **BUCKET,
        "prefix": {
            "type": "string",
            "description": "Only files under this path, e.g. 'invoices/2026/'.",
        },
        **LIMIT,
        "cursor": {"type": "string", "description": "From the previous page's next cursor."},
    },
    ["bucket"],
    probe=("GET", "/envs/{env}/buckets/{bucket}/objects"),
)
async def list_objects(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(
        f"/envs/{env}/buckets/{args['bucket']}/objects",
        params={key: args.get(key) for key in ("prefix", "limit", "cursor")},
    )


@tool(
    "create_share_link",
    "A temporary link to one file that anyone holding it can open, for as long as you choose.",
    {
        **ENV,
        **BUCKET,
        "key": {"type": "string", "description": "The file's path in the bucket."},
        "expires_in": {
            "type": "integer",
            "minimum": 60,
            "description": "Seconds until the link stops working.",
        },
        "permissions": {"type": "string", "enum": ["view", "download", "both"]},
        "label": {"type": "string"},
    },
    ["bucket", "key"],
    probe=("POST", "/envs/{env}/buckets/{bucket}/shares"),
)
async def create_share_link(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(
        f"/envs/{env}/buckets/{args['bucket']}/shares",
        json={
            key: args[key] for key in ("key", "expires_in", "permissions", "label") if key in args
        },
    )


# ── mail ─────────────────────────────────────────────────────────────────────


@tool(
    "list_mail_templates",
    "List the environment's email templates and whether each is published.",
    {**ENV},
    probe=("GET", "/envs/{env}/mail-templates"),
)
async def list_mail_templates(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/mail-templates")


@tool(
    "get_mail_template",
    "Get one email template: subject, content and the values it expects.",
    {**ENV, "name": {"type": "string", "description": "The template's name."}},
    ["name"],
    probe=("GET", "/envs/{env}/mail-templates/{name}"),
)
async def get_mail_template(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/mail-templates/{args['name']}")


@tool(
    "send_email",
    "Send an email through the environment's mail provider, from a template (with data) or with a subject and body. Real mail goes out: confirm with 'send'.",
    {
        **ENV,
        "to": {"type": "array", "items": {"type": "string"}, "description": "Recipient addresses."},
        "template": {"type": "string", "description": "A published template's name."},
        "data": {"type": "object", "description": "Values the template uses."},
        "subject": {"type": "string"},
        "html": {"type": "string"},
        "text": {"type": "string"},
    },
    ["to"],
    probe=("POST", "/envs/{env}/mail/send"),
    destructive=False,
    open_world=True,
    confirm=lambda args: "send",
)
async def send_email(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(
        f"/envs/{env}/mail/send",
        json={
            key: args[key]
            for key in ("to", "template", "data", "subject", "html", "text")
            if key in args
        },
    )


@tool(
    "list_mail_log",
    "Messages sent, scheduled or suppressed, newest first.",
    {
        **ENV,
        "q": {"type": "string", "description": "Search recipients and subjects."},
        "status": {"type": "string", "description": "e.g. 'failed' or 'sent'."},
        "template": {"type": "string"},
    },
    probe=("GET", "/envs/{env}/mail/log"),
)
async def list_mail_log(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(
        f"/envs/{env}/mail/log", params={key: args.get(key) for key in ("q", "status", "template")}
    )


@tool(
    "retry_email",
    "Send a logged message again, e.g. one that failed.",
    {**ENV, "id": {"type": "string", "description": "The message's id from the mail log."}},
    ["id"],
    probe=("POST", "/envs/{env}/mail/log/{id}/retry"),
    open_world=True,
)
async def retry_email(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(f"/envs/{env}/mail/log/{args['id']}/retry")


# ── webhooks ─────────────────────────────────────────────────────────────────


@tool(
    "list_webhooks",
    "List the outgoing webhooks: where events go and which events.",
    {**ENV},
    probe=("GET", "/envs/{env}/webhooks"),
)
async def list_webhooks(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/webhooks")


@tool(
    "list_webhook_deliveries",
    "Recent webhook deliveries and how each receiver answered.",
    {**ENV},
    probe=("GET", "/envs/{env}/webhook-deliveries"),
)
async def list_webhook_deliveries(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/webhook-deliveries")


@tool(
    "list_inbound_hooks",
    "List the incoming webhook endpoints other services call, and the flow each one starts.",
    {**ENV},
    probe=("GET", "/envs/{env}/inbound-hooks"),
)
async def list_inbound_hooks(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/inbound-hooks")


# ── what happened ────────────────────────────────────────────────────────────


@tool(
    "list_requests",
    "Recent API requests with status, timing and correlation ids. Filters are passed through, e.g. {status: '500'}.",
    {**ENV, "filters": {"type": "object", "description": "Query filters for the request history."}},
    probe=("GET", "/envs/{env}/requests"),
)
async def list_requests(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/requests", params=args.get("filters") or None)


@tool(
    "get_request",
    "One API request in full: who made it, what ran and how it ended.",
    {**ENV, "request_id": {"type": "string"}},
    ["request_id"],
    probe=("GET", "/envs/{env}/requests/{request_id}"),
)
async def get_request(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/requests/{args['request_id']}")


@tool(
    "search_logs",
    "Search the environment's application and access logs.",
    {
        **ENV,
        "q": {"type": "string", "description": "Text to look for."},
        "minutes": {"type": "integer", "minimum": 1, "description": "How far back to look."},
        **LIMIT,
    },
    probe=("GET", "/envs/{env}/logs"),
)
async def search_logs(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(
        f"/envs/{env}/logs", params={key: args.get(key) for key in ("q", "minutes", "limit")}
    )


@tool(
    "list_errors",
    "Failures grouped by what went wrong and where, with counts.",
    {**ENV, "days": {"type": "integer", "minimum": 1, "maximum": 90, "default": 7}},
    probe=("GET", "/envs/{env}/observability/errors"),
)
async def list_errors(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/observability/errors", params={"days": args.get("days")})


@tool(
    "list_alarms",
    "List the alarms watching this environment and whether any is firing.",
    {**ENV},
    probe=("GET", "/envs/{env}/alarms"),
)
async def list_alarms(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/alarms")


# ── secrets ──────────────────────────────────────────────────────────────────


@tool(
    "list_secrets",
    "List the environment's secrets by name. Values are never returned.",
    {**ENV},
    probe=("GET", "/envs/{env}/secrets"),
)
async def list_secrets(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/secrets")


@tool(
    "set_secret",
    "Set a secret's value, encrypted at rest; flows read it by name. It may replace a value in use: confirm with the secret's name.",
    {
        **ENV,
        "name": {"type": "string", "description": "e.g. 'STRIPE_KEY'."},
        "value": {"type": "string"},
        "description": {"type": "string"},
    },
    ["name", "value"],
    probe=("PUT", "/envs/{env}/secrets/{name}"),
    destructive=True,
    idempotent=True,
    confirm=lambda args: args["name"],
)
async def set_secret(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.put(
        f"/envs/{env}/secrets/{args['name']}",
        json={key: args[key] for key in ("value", "description") if key in args},
    )


# ── shipping and safety nets ─────────────────────────────────────────────────


@tool(
    "promote_environment",
    "Copy this environment's definitions to another one. Runs as a dry run unless dry_run is false: read the plan, then confirm with the target's name.",
    {
        **ENV,
        "to": {
            "type": "string",
            "description": "The environment to promote to, e.g. 'production'.",
        },
        "dry_run": {"type": "boolean", "default": True},
        "include": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Only these kinds of definition.",
        },
    },
    ["to"],
    probe=("POST", "/envs/{env}/promote"),
    destructive=True,
    confirm=lambda args: None if args.get("dry_run", True) else args["to"],
)
async def promote_environment(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    body: dict[str, Any] = {"to": args["to"], "dry_run": args.get("dry_run", True)}
    if "include" in args:
        body["include"] = args["include"]
    return await client.post(f"/envs/{env}/promote", json=body)


@tool(
    "list_versions",
    "The live API and every version served next to it.",
    {**ENV},
    probe=("GET", "/envs/{env}/versions"),
)
async def list_versions(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/versions")


@tool(
    "list_snapshots",
    "List the environment's snapshots (name, note, when taken, whether each read back whole), the schedule, and `health`: a plain reading of whether backups are on track.",
    {**ENV},
    probe=("GET", "/envs/{env}/snapshots"),
)
async def list_snapshots(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/snapshots")


@tool(
    "create_snapshot",
    "Take a snapshot of the environment now, e.g. before a big change.",
    {**ENV, "name": {"type": "string"}, "note": {"type": "string"}},
    probe=("POST", "/envs/{env}/snapshots"),
    destructive=False,
)
async def create_snapshot(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(
        f"/envs/{env}/snapshots", json={key: args[key] for key in ("name", "note") if key in args}
    )


# ── AI ───────────────────────────────────────────────────────────────────────


@tool(
    "list_ai_models",
    "List the AI models the environment can use, by alias, with their provider.",
    {**ENV},
    probe=("GET", "/envs/{env}/ai/models"),
)
async def list_ai_models(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/ai/models")


@tool(
    "search_by_meaning",
    "Find a resource's records closest in meaning to some text, using its vector field.",
    {
        **ENV,
        "resource": {"type": "string", "description": "The resource to search."},
        "text": {"type": "string", "description": "What to look for, in plain words."},
        "field": {
            "type": "string",
            "description": "The vector field, if the resource has more than one.",
        },
        **LIMIT,
    },
    ["resource", "text"],
    probe=("POST", "/envs/{env}/ai/search/{resource}"),
    read_only=True,
    open_world=True,
)
async def search_by_meaning(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(
        f"/envs/{env}/ai/search/{args['resource']}",
        json={key: args[key] for key in ("text", "field", "limit") if key in args},
    )


# ── agents and knowledge ─────────────────────────────────────────────────


@tool(
    "list_agents",
    "List the environment's agents: their model, tools, knowledge and who may run them.",
    {**ENV},
    probe=("GET", "/envs/{env}/agents"),
)
async def list_agents(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/agents")


@tool(
    "run_agent",
    "Run an agent and get its answer. If it stops to ask about a step, the answer says so: use decide_agent_run after checking with the user.",
    {
        **ENV,
        "name": {"type": "string", "description": "The agent's name."},
        "input": {"type": "string", "description": "What to ask it."},
        "thread": {"type": "string", "description": "Carry on an earlier conversation."},
    },
    ["name", "input"],
    probe=("POST", "/envs/{env}/agents/{name}/runs"),
    open_world=True,
)
async def run_agent(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    body = {key: args[key] for key in ("input", "thread") if key in args}
    return await client.post(f"/envs/{env}/agents/{args['name']}/runs", json=body)


@tool(
    "list_agent_runs",
    "Recent agent runs, newest first. Filter by agent or status, e.g. 'waiting'.",
    {**ENV, "agent": {"type": "string"}, "status": {"type": "string"}},
    probe=("GET", "/envs/{env}/agent-runs"),
)
async def list_agent_runs(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(
        f"/envs/{env}/agent-runs", params={key: args.get(key) for key in ("agent", "status")}
    )


@tool(
    "get_agent_run",
    "One agent run, step by step: every model call and tool call, with what went in and what came back.",
    {**ENV, "run_id": {"type": "string"}},
    ["run_id"],
    probe=("GET", "/envs/{env}/agent-runs/{run_id}"),
)
async def get_agent_run(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.get(f"/envs/{env}/agent-runs/{args['run_id']}")


@tool(
    "decide_agent_run",
    "Approve or decline the steps a run is waiting on, and carry it on. Check with the user first: confirm with the run's id.",
    {
        **ENV,
        "run_id": {"type": "string"},
        "approve": {
            "type": "boolean",
            "description": "Approve the waiting steps, or decline them.",
        },
    },
    ["run_id", "approve"],
    probe=("POST", "/envs/{env}/agent-runs/{run_id}/decide"),
    destructive=True,
    confirm=lambda args: args["run_id"],
)
async def decide_agent_run(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    return await client.post(
        f"/envs/{env}/agent-runs/{args['run_id']}/decide", json={"approve": args["approve"]}
    )


@tool(
    "search_knowledge",
    "Search a knowledge base, by meaning and by words together.",
    {
        **ENV,
        "base": {"type": "string", "description": "The knowledge base's name."},
        "query": {"type": "string"},
        **LIMIT,
    },
    ["base", "query"],
    probe=("POST", "/envs/{env}/knowledge-bases/{base}/search"),
    read_only=True,
    open_world=True,
)
async def search_knowledge(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    limit = min(int(args.get("limit") or 5), 20)
    return await client.post(
        f"/envs/{env}/knowledge-bases/{args['base']}/search",
        json={"query": args["query"], "limit": limit},
    )


@tool(
    "add_knowledge",
    "Add a document to a knowledge base, as text or a web page's address. It's split and embedded in the background.",
    {
        **ENV,
        "base": {"type": "string", "description": "The knowledge base's name."},
        "title": {"type": "string"},
        "text": {"type": "string"},
        "url": {"type": "string", "description": "A page to read instead of sending text."},
    },
    ["base"],
    probe=("POST", "/envs/{env}/knowledge-bases/{base}/documents"),
    open_world=True,
)
async def add_knowledge(client: ServiceClient, env: str, args: dict[str, Any]) -> Any:
    body = {key: args[key] for key in ("title", "text", "url") if key in args}
    return await client.post(f"/envs/{env}/knowledge-bases/{args['base']}/documents", json=body)


# The tools defined first, before probes and confirmations existed: what each one calls, and which can't be undone.
_EARLIER: dict[str, tuple[str, str]] = {
    "list_environments": ("GET", "/envs"),
    "list_resources": ("GET", "/envs/{env}/resources"),
    "get_resource": ("GET", "/envs/{env}/resources/{name}"),
    "create_resource": ("POST", "/envs/{env}/resources"),
    "update_resource": ("PUT", "/envs/{env}/resources/{name}"),
    "delete_resource": ("DELETE", "/envs/{env}/resources/{name}"),
    "migrate_resource": ("POST", "/envs/{env}/resources/{name}/migrate"),
    "get_schema_changes": ("GET", "/envs/{env}/resources/{name}/schema"),
    "list_records": ("GET", "/envs/{env}/resources/{name}/records"),
    "create_record": ("POST", "/envs/{env}/resources/{name}/records"),
    "update_record": ("PATCH", "/envs/{env}/resources/{name}/records/{id}"),
    "delete_record": ("DELETE", "/envs/{env}/resources/{name}/records/{id}"),
    "import_records": ("POST", "/envs/{env}/resources/{name}/import"),
    "list_tables": ("GET", "/envs/{env}/database"),
    "describe_table": ("GET", "/envs/{env}/database/tables/{table}"),
    "run_sql": ("POST", "/envs/{env}/database/query"),
    "update_environment": ("PATCH", "/envs/{env}"),
    "delete_environment": ("DELETE", "/envs/{env}"),
    "run_flow": ("POST", "/envs/{env}/flows/{name}/run"),
    "list_flows": ("GET", "/envs/{env}/flows"),
    "list_policies": ("GET", "/envs/{env}/policies"),
    "list_users": ("GET", "/envs/{env}/auth/users"),
    "create_api_key": ("POST", "/envs/{env}/keys"),
    "revoke_api_key": ("POST", "/envs/{env}/keys/{key_id}/revoke"),
}
_CONFIRMATIONS: dict[str, Any] = {
    "delete_resource": lambda args: args["name"],
    "delete_record": lambda args: args["id"],
    "delete_environment": lambda args: args["env"],
    "revoke_api_key": lambda args: args["key_id"],
    "run_sql": lambda args: "write" if args.get("allow_write") else None,
    "manage_definition": lambda args: args.get("key") if args["action"] == "delete" else None,
    "request_platform": lambda args: args["path"] if args["method"] == "DELETE" else None,
}

BY_NAME = {item.name: item for item in TOOLS}
for _name, _probe in _EARLIER.items():
    BY_NAME[_name].probe = _probe
for _name, _confirm in _CONFIRMATIONS.items():
    BY_NAME[_name].set_confirm(_confirm)
DEFINITION_KINDS = BY_NAME["manage_definition"].inputSchema["properties"]["kind"]["enum"]
BY_NAME["manage_definition"].probes = [
    ("GET", f"/envs/{{env}}/{kind}") for kind in DEFINITION_KINDS
]
# The escape hatch is shown to any key: every path it requests is held to the key's scopes like any other call.
BY_NAME["request_platform"].probes = [
    ("GET", "/envs/{env}/" + kind) for kind in DEFINITION_KINDS
] + [("GET", "/envs/{env}/overview")]


def tool_views(tools: list[Tool] | None = None) -> list[dict[str, Any]]:
    return [item.view() for item in (TOOLS if tools is None else tools)]


def usable(item: Tool, scopes: tuple[str, ...] | list[str], env: str) -> bool:
    """Whether a key holding *scopes* may use *item* at all: no scopes or an administrator's means every tool."""
    if not scopes or "*" in scopes or "admin:*" in scopes:
        return True
    probes = item.probes or ([item.probe] if item.probe else [])
    for method, path in probes:
        concrete = re.sub(r"\{[a-z_]+\}", "x", path.replace("{env}", env))
        if key_scopes.allows(scopes, method, f"/platform/v1{concrete}"):
            return True
    return False


def needs_confirmation(item: Tool, arguments: dict[str, Any]) -> None:
    """Refuse a call that can't be undone until it repeats the value asked for, after the user has agreed."""
    if item.confirm is None:
        return
    expected = item.confirm(arguments)
    if expected is None or arguments.get("confirm") == expected:
        return
    raise ToolError(
        f"{item.title} can't be undone. Check with the user first, then call it again with "
        f"confirm set to {expected!r}."
    )


_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}
_PATH_ARGUMENTS = {
    "env", "id", "key", "key_id", "table", "bucket", "run_id", "job_id", "request_id", "resource", "base",
}  # fmt: skip
# Tools whose ``name`` or ``key`` goes in a request body, not a URL: an object key may hold slashes.
_BODY_NAMES = {"create_api_key", "create_environment", "create_bucket", "create_snapshot"}
_BODY_KEYS = {"create_share_link"}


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
        is_path = (name in _PATH_ARGUMENTS and not (name == "key" and item.name in _BODY_KEYS)) or (
            name == "name" and item.name not in _BODY_NAMES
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
    needs_confirmation(item, {**arguments, "env": env})
    try:
        return await item.run(client, env, arguments)
    except ServiceError as exc:
        raise ToolError(f"the management API refused the call ({exc.status}): {exc}") from exc
