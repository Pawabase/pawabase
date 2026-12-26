"""Every kind of thing that can be written in ``.pwa``: how to read it from an environment, compare it
and write it back. All of it goes through the Platform API, so code can do exactly what the API can,
checked exactly as strictly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from control.control.code import syntax
from control.control.definitions import bodies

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


@dataclass(frozen=True)
class Kind:
    word: str  #: the keyword in code
    path: str  #: under ``/platform/v1``
    model: type[BaseModel] | None
    file: str  #: where new declarations are written
    style: str = "definition"  #: definition | put | rest | single | env | secret
    item_key: str = "name"  #: the field that addresses an item in its URL
    update: str = "PUT"


_DEFINITION_BODY: dict[str, type[BaseModel]] = {
    "schemas": bodies.SchemaBody,
    "policies": bodies.PolicyBody,
    "resources": bodies.ResourceBody,
    "buckets": bodies.BucketBody,
    "mail-templates": bodies.MailTemplateBody,
}


def _definition(word: str, path: str, file: str) -> Kind:
    return Kind(word, path, _DEFINITION_BODY[path], file)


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
    Kind("mail_kit", "mail/kit", bodies.KitBody, "mail", style="single"),
    _definition("mail_template", "mail-templates", "mail"),
    _definition("bucket", "buckets", "storage"),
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


def canonical(kind: Kind, data: dict[str, Any], *, strict: bool = False) -> dict[str, Any]:
    """One declaration in the form it is compared and printed in: defaults left out, names kept.

    Raises :class:`pydantic.ValidationError` when *strict* and the API would refuse it.
    """
    if kind.style == "env":
        return scrub(data)
    if kind.style == "secret":
        return {k: v for k, v in data.items() if k in ("name", "description") and v}
    assert kind.model is not None
    clean = {k: v for k, v in data.items() if v is not None and k not in NEVER}
    try:
        out = kind.model.model_validate(clean).model_dump(
            mode="json", exclude_defaults=True, by_alias=True
        )
    except ValidationError:
        if strict:
            raise
        out = {k: v for k, v in clean.items() if k in kind.model.model_fields}
    out = {k: v for k, v in out.items() if k not in NEVER and v not in (None,)}
    name_property = syntax.NAME_PROPERTY.get(kind.word, "name")
    if clean.get(name_property) not in (None, ""):
        out[name_property] = clean[name_property]
    if kind.word == "resource":
        if out.get("table") == out.get("name"):
            out.pop("table", None)
        if not out.get("indexes"):
            out.pop("indexes", None)
    return out


def shape(kind: Kind, data: dict[str, Any]) -> Any:
    """What makes two declarations the same."""
    return canonical(kind, data)


def key_of(kind: Kind, data: dict[str, Any]) -> str:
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
