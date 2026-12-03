"""JSON Schemas for what Pawabase accepts as code: a resource, a policy, a route, a flow, a blueprint and the rest.

Served at ``/schemas/v1/<name>.json`` so an editor can check a definition before it is deployed. They are made from the very models the
server validates requests with, so they cannot drift from what it accepts.
"""

from __future__ import annotations

from typing import Any

from sillo import HttpContext, SilloApp, json
from sillo.exceptions import HTTPException

from pawabase_server.routes.platform import definitions as bodies

BASE = "https://schemas.pawabase.com/v1"

#: The name in the address -> the model the server checks that kind of definition with.
MODELS = {
    "resource": bodies.ResourceBody,
    "policy": bodies.PolicyBody,
    "route": bodies.RouteBody,
    "flow": bodies.FlowBody,
    "bucket": bodies.BucketBody,
    "mail-template": bodies.MailTemplateBody,
    "subscription": bodies.SubscriptionBody,
    "webhook": bodies.WebhookBody,
    "inbound-hook": bodies.InboundHookBody,
    "schedule": bodies.ScheduleBody,
}

#: Which definitions a blueprint holds, under which key.
BLUEPRINT = {
    "resources": "resource",
    "policies": "policy",
    "routes": "route",
    "flows": "flow",
    "inbound-hooks": "inbound-hook",
    "schedules": "schedule",
}


def schema_of(name: str) -> dict[str, Any] | None:
    """The JSON Schema called *name* (a definition kind, ``blueprint``, or ``index``), or ``None``."""
    if name in MODELS:
        schema = MODELS[name].model_json_schema()
        schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
        schema["$id"] = f"{BASE}/{name}.json"
        return schema
    if name == "blueprint":
        return {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "$id": f"{BASE}/blueprint.json",
            "title": "Pawabase blueprint",
            "description": "A whole environment as one file: its definitions, roles, sign-in settings and settings.",
            "type": "object",
            "required": ["format", "version"],
            "properties": {
                "format": {"const": "pawabase.blueprint"},
                "version": {"const": 1},
                "name": {"type": "string"},
                "description": {"type": "string"},
                "source": {"type": "object"},
                "definitions": {
                    "type": "object",
                    "properties": {key: {"type": "array", "items": {"$ref": f"{BASE}/{kind}.json"}} for key, kind in BLUEPRINT.items()},
                },
                "roles": {"type": "array"},
                "auth": {"type": "object"},
                "settings": {"type": "object"},
            },
        }
    if name == "index":
        return {"schemas": {key: f"{BASE}/{key}.json" for key in [*MODELS, "blueprint"]}}
    return None


def register(app: SilloApp) -> None:
    @app.get("/schemas/v1/{name}", exclude_from_schema=True)
    async def schema(ctx: HttpContext, name: str):
        """``/schemas/v1/resource.json``, ``/schemas/v1/blueprint.json``, and ``/schemas/v1/index.json`` listing them."""
        found = schema_of(name.removesuffix(".json"))
        if found is None:
            raise HTTPException(status_code=404, detail="no such schema")
        return json(found, headers={"cache-control": "public, max-age=3600", "access-control-allow-origin": "*"})
