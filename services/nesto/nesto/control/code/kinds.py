"""Every kind of thing that can be written in ``.pwa``: how to read it from an environment, compare it
and write it back. All of it goes through the Platform API, so code can do exactly what the API can,
checked exactly as strictly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from nesto.control.code import syntax
from nesto.control.definitions import bodies

#: Organization roles every environment has; they are Pawabase's, not the environment's.
BUILTIN_ROLES = ("owner", "admin", "member", "viewer")

#: Keys whose values are credentials, wherever they sit: they belong to the environment, never to the code.
CREDENTIAL = re.compile(
    r"(^|_)(secret|password|passwd|private_key|api_key|client_secret|token|key|credentials?|dsn)$",
    re.I,
)
#: …except these, which only look like it.
NOT_CREDENTIAL = {
    "key_field",
    "sort_key",
    "public_key",
    "site_key",
    "primary_key",
    "idempotency_key",
    "key_id",
    "kid",
    "token_profiles",
}

#: Request fields that are never part of the code.
NEVER = {"id", "secret", "provision_table", "apply_schema"}
#: Kinds whose ``secret`` is the *name* of an environment secret, not a credential: it belongs in code, and
#: leaving it out of a replace would clear it.
SECRET_IS_A_NAME = {"connection"}


def _never(kind: Kind) -> set[str]:
    return NEVER - {"secret"} if kind.word in SECRET_IS_A_NAME else NEVER


@dataclass(frozen=True)
class Kind:
    word: str  #: the keyword in code
    path: str  #: under ``/platform/v1/envs/{env}``
    model: type[BaseModel] | None
    file: str  #: where new declarations are written
    style: str = "definition"  #: definition | put | rest | single | env | secret
    item_key: str = "name"  #: the field that addresses an item in its URL
    update: str = "PUT"


_DEFINITION_BODY: dict[str, type[BaseModel]] = {
    "schemas": bodies.SchemaBody,
    "policies": bodies.PolicyBody,
    "resources": bodies.ResourceBody,
    "routes": bodies.RouteBody,
    "flows": bodies.FlowBody,
    "connections": bodies.AgentConnectionBody,
    "knowledge-bases": bodies.KnowledgeBaseBody,
    "agents": bodies.AgentBody,
    "buckets": bodies.BucketBody,
    "mail-templates": bodies.MailTemplateBody,
    "subscriptions": bodies.SubscriptionBody,
    "webhooks": bodies.WebhookBody,
    "inbound-hooks": bodies.InboundHookBody,
    "schedules": bodies.ScheduleBody,
}


def _definition(word: str, path: str, file: str, item_key: str = "name") -> Kind:
    return Kind(word, path, _DEFINITION_BODY[path], file, item_key=item_key)


#: In the order things are created: what is named comes before what names it.
ALL: tuple[Kind, ...] = (
    Kind("settings", "settings", None, "settings", style="env"),
    Kind("auth", "auth", None, "settings", style="env"),
    Kind("secret", "secrets", None, "settings", style="secret"),
    Kind("role", "auth/roles", bodies.RoleBody, "access", style="put"),
    Kind(
        "org_permission",
        "auth/org-permissions",
        bodies.PermissionDefinition,
        "access",
        style="put",
        item_key="key",
    ),
    Kind("org_role", "auth/org-roles", bodies.RoleDefinition, "access", style="put", item_key="key"),
    _definition("schema", "schemas", "tables"),
    _definition("policy", "policies", "access"),
    _definition("resource", "resources", "tables"),
    Kind("ai_provider", "ai/providers", bodies.ProviderBody, "ai", style="rest", update="PATCH"),
    Kind("ai_model", "ai/models", bodies.ModelBody, "ai", style="rest", item_key="alias", update="PATCH"),
    Kind("mail_kit", "mail/kit", bodies.KitBody, "mail", style="single"),
    _definition("mail_template", "mail-templates", "mail"),
    _definition("flow", "flows", "flows"),
    _definition("route", "routes", "api", item_key="id"),
    _definition("bucket", "buckets", "storage"),
    _definition("subscription", "subscriptions", "events"),
    _definition("webhook", "webhooks", "api"),
    _definition("inbound_hook", "inbound-hooks", "api", item_key="slug"),
    _definition("schedule", "schedules", "events"),
    _definition("connection", "connections", "ai"),
    _definition("knowledge_base", "knowledge-bases", "ai"),
    _definition("agent", "agents", "ai"),
    Kind(
        "realtime_channel",
        "realtime-channels",
        bodies.ChannelBody,
        "realtime",
        style="rest",
        item_key="id",
        update="PATCH",
    ),
    Kind("status_page", "status-page", bodies.PageBody, "operations", style="single"),
    Kind("alarm", "alarms", bodies.AlarmBody, "operations", style="rest", item_key="id", update="PATCH"),
    Kind(
        "machine",
        "auth/machines",
        bodies.MachineCreate,
        "access",
        style="rest",
        item_key="id",
        update="PATCH",
    ),
    Kind(
        "dashboard",
        "dashboards",
        bodies.DashboardBody,
        "dashboards",
        style="rest",
        item_key="id",
        update="PATCH",
    ),
)
BY_WORD = {kind.word: kind for kind in ALL}


def scrub(value: Any) -> Any:
    """*value* without credentials: they belong to the environment, never to the code."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if (
                isinstance(item, str)
                and item
                and str(key) not in NOT_CREDENTIAL
                and CREDENTIAL.search(str(key))
            ):
                continue
            out[key] = scrub(item)
        return out
    if isinstance(value, list):
        return [scrub(item) for item in value]
    return value


def keep_credentials(new: Any, live: Any) -> Any:
    """*new* with the credentials of *live* put back where the code left them out."""
    if not isinstance(new, dict) or not isinstance(live, dict):
        return new
    out = {key: keep_credentials(item, live.get(key)) for key, item in new.items()}
    for key, item in live.items():
        if (
            key not in out
            and isinstance(item, str)
            and str(key) not in NOT_CREDENTIAL
            and CREDENTIAL.search(str(key))
        ):
            out[key] = item
    return out


def flow_definition(definition: Any) -> dict[str, Any]:
    """A flow graph as code knows it: steps and connections, without where the canvas drew them."""
    definition = definition or {}
    nodes = []
    for node in definition.get("nodes") or []:
        data = node.get("data") or {}
        block = str(data.get("block") or node.get("type"))
        config = dict(data.get("config") or {})
        nodes.append({"id": node.get("id"), "data": {"block": block, "config": config}})
    edges = []
    for edge in definition.get("edges") or []:
        entry = {"source": edge.get("source"), "target": edge.get("target")}
        if edge.get("sourceHandle") not in (None, "", "next"):
            entry["sourceHandle"] = edge["sourceHandle"]
        edges.append(entry)
    return {"nodes": nodes, "edges": edges}


def canonical(kind: Kind, data: dict[str, Any], *, strict: bool = False) -> dict[str, Any]:
    """One declaration in the form it is compared and printed in: defaults left out, names kept.

    Raises :class:`pydantic.ValidationError` when *strict* and the API would refuse it.
    """
    if kind.style == "env":
        return scrub(data)
    if kind.style == "secret":
        return {k: v for k, v in data.items() if k in ("name", "description") and v}
    assert kind.model is not None
    never = _never(kind)
    clean = {k: v for k, v in data.items() if v is not None and k not in never}
    if kind.word == "ai_provider":
        clean.setdefault("key", "-")  # write-only: the environment holds it
    try:
        out = kind.model.model_validate(clean).model_dump(
            mode="json", exclude_defaults=True, by_alias=True
        )
    except ValidationError:
        if strict:
            raise
        out = {k: v for k, v in clean.items() if k in kind.model.model_fields}
    out = {k: v for k, v in out.items() if k not in never and v not in (None,)}
    name_property = syntax.NAME_PROPERTY.get(kind.word, "name")
    for key in (name_property, "method", "path"):
        named = key == name_property or key in kind.model.model_fields
        if clean.get(key) not in (None, "") and named:
            out[key] = clean[key]
    if kind.word == "flow":
        out["definition"] = flow_definition(out.get("definition"))
    if kind.word == "resource":
        if out.get("table") == out.get("name"):
            out.pop("table", None)
        if not out.get("indexes"):
            out.pop("indexes", None)
    if kind.word == "inbound_hook" and out.get("name") == out.get("slug"):
        out.pop("name", None)
    if kind.word == "ai_provider" and out.get("key") == "-":
        out.pop("key")
    return out


def shape(kind: Kind, data: dict[str, Any]) -> Any:
    """What makes two declarations the same: order of a flow's steps and connections doesn't."""
    out = canonical(kind, data)
    if kind.word == "flow":
        definition = out["definition"]
        out = {
            **out,
            "definition": {
                "nodes": sorted(definition["nodes"], key=lambda n: str(n["id"])),
                "edges": sorted(
                    definition["edges"],
                    key=lambda e: (
                        str(e["source"]),
                        str(e.get("sourceHandle", "")),
                        str(e["target"]),
                    ),
                ),
            },
        }
    return out


def key_of(kind: Kind, data: dict[str, Any]) -> str:
    if kind.word == "route":
        return f"{str(data.get('method', 'POST')).upper()} {data.get('path')}"
    if kind.style in ("env", "single"):
        return kind.word
    if kind.word in ("org_role", "org_permission"):
        return str(data.get("key"))
    return str(data.get(syntax.NAME_PROPERTY.get(kind.word, "name")))


def is_listed(kind: Kind, row: dict[str, Any]) -> bool:
    """Whether a row the API lists is the environment's own, not one Pawabase provides."""
    if kind.word in ("org_role", "org_permission"):
        return (
            bool(row.get("key")) and not row.get("system") and row.get("key") not in BUILTIN_ROLES
        )
    return True
