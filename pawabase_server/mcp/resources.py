"""MCP resources: an environment's definitions as documents a client can read and attach.

``pawabase://{env}/{kind}`` lists one kind of definition, ``pawabase://{env}/{kind}/{name}`` is one of them, and
``pawabase://guide`` explains how to work with Pawabase. Every read is a management call made as the session's key, so
it is held to the same scopes and environment as the tools.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from pawabase_server.core.clients import ServiceError
from pawabase_server.mcp.protocol import ToolError

SCHEME = "pawabase://"
JSON = "application/json"
MARKDOWN = "text/markdown"

#: Kinds a client can list, with what each list is. The path under ``/platform/v1/envs/{env}``.
LISTS: dict[str, tuple[str, str]] = {
    "overview": (
        "Environment overview",
        "What the environment holds, how it's doing and what changed lately.",
    ),
    "resources": ("Resources", "Every table definition: fields, operations, relations and access."),
    "schemas": ("Schemas", "Shared field sets resources reuse."),
    "policies": ("Policies", "The named rules that decide who can do what."),
    "flows": ("Flows", "Automations: what starts each one and what it does."),
    "routes": ("Routes", "Custom endpoints and what each one runs."),
    "schedules": ("Schedules", "What runs on a timetable."),
    "webhooks": ("Webhooks", "Where events are sent."),
    "mail-templates": ("Email templates", "Every email the app can send."),
    "buckets": ("Buckets", "File storage and who can read or write each bucket."),
    "openapi": ("API document", "The OpenAPI document for every endpoint the environment serves."),
}
#: Kinds with one document per name.
ITEMS: dict[str, tuple[str, str]] = {
    "resources": ("Resource", "One table definition."),
    "schemas": ("Schema", "One shared field set."),
    "policies": ("Policy", "One named rule."),
    "flows": ("Flow", "One flow: its trigger and steps."),
    "routes": ("Route", "One custom endpoint."),
    "schedules": ("Schedule", "One schedule."),
    "webhooks": ("Webhook", "One webhook."),
    "mail-templates": ("Email template", "One email template."),
    "buckets": ("Bucket", "One bucket's settings."),
    "flow-runs": ("Flow run", "One flow run with each step's input, output and error."),
}
_SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")

GUIDE = """\
# Working with Pawabase

Pawabase is one system for an app's data, auth, storage, flows and APIs. Each environment
(development, staging, production) holds its own definitions and data.

## Build in this order

1. **Data.** `create_resource` defines a table; every resource is already a REST API.
   `get_schema_changes` previews the SQL, `migrate_resource` applies it.
2. **Access.** Policies decide who may read or write which rows (`list_policies`,
   `manage_definition` with kind `policies`). Write the rule once, reuse it everywhere.
3. **Automation.** Flows run on record changes, schedules, webhooks or calls. Check
   `list_flow_runs` and `get_flow_run` to see what happened.
4. **Storage and mail.** Buckets hold files (`create_bucket`, `create_share_link`); templates
   send email (`send_email`).
5. **Ship.** `promote_environment` with `dry_run` shows what would change in the target;
   run it for real only after the user has read that plan.

## Ground rules

- Calls that can't be undone ask for `confirm`. Ask the user first, then repeat the value
  the error names. Never guess it.
- A refusal that names a scope is a permission boundary. Tell the user which scope the key
  needs; don't retry.
- Prefer record tools over SQL writes: they run policies, flows and webhooks.
- Secrets are write-only. Flows read them by name; nobody reads them back.

## Look things up

Read `pawabase://{env}/overview` first, then the kind you need, such as
`pawabase://{env}/resources` or `pawabase://{env}/flows/{name}`.
"""


class Resources:
    """The documents one session may read."""

    def __init__(
        self,
        client: Any,
        default_env: str,
        check_env: Callable[[Any], None],
        readable: Callable[[str], bool],
    ):
        self.client = client
        self.env = default_env
        self.check_env = check_env
        self.readable = readable

    def listing(self) -> list[dict[str, Any]]:
        out = [
            {
                "uri": f"{SCHEME}guide",
                "name": "guide",
                "title": "Working with Pawabase",
                "description": "How to build with these tools, and the rules they follow.",
                "mimeType": MARKDOWN,
            }
        ]
        for kind, (title, description) in LISTS.items():
            if self.readable(f"/envs/{self.env}/{kind}"):
                out.append(
                    {
                        "uri": f"{SCHEME}{self.env}/{kind}",
                        "name": f"{self.env}-{kind}",
                        "title": f"{title} ({self.env})",
                        "description": description,
                        "mimeType": JSON,
                    }
                )
        return out

    def templates(self) -> list[dict[str, Any]]:
        out = []
        for kind, (title, description) in ITEMS.items():
            if self.readable(f"/envs/{self.env}/{kind}/x"):
                out.append(
                    {
                        "uriTemplate": f"{SCHEME}{{env}}/{kind}/{{name}}",
                        "name": kind,
                        "title": title,
                        "description": description,
                        "mimeType": JSON,
                    }
                )
        return out

    async def read(self, uri: str) -> dict[str, Any]:
        if uri == f"{SCHEME}guide":
            return {"contents": [{"uri": uri, "mimeType": MARKDOWN, "text": GUIDE}]}
        if not uri.startswith(SCHEME):
            raise ToolError(f"not a Pawabase resource: {uri!r}")
        parts = uri[len(SCHEME) :].split("/")
        if len(parts) == 2 and parts[1] in LISTS:
            env, kind, name = parts[0], parts[1], None
        elif len(parts) == 3 and parts[1] in ITEMS:
            env, kind, name = parts
        else:
            raise ToolError(f"no such resource: {uri!r}")
        if not all(_SAFE.match(part) for part in parts):
            raise ToolError(f"no such resource: {uri!r}")
        self.check_env(env)
        path = f"/envs/{env}/{kind}" + (f"/{name}" if name else "")
        try:
            body = await self.client.get(path)
        except ServiceError as exc:
            raise ToolError(f"couldn't read {uri} ({exc.status}): {exc}") from exc
        text = json.dumps(body, indent=2, default=str)
        return {"contents": [{"uri": uri, "mimeType": JSON, "text": text}]}
