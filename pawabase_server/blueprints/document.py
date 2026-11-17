"""What a blueprint (format 2) may say, checked before anything is created.

A blueprint describes a whole app: its settings and infrastructure, sign-in (methods, providers, emails, branding, bot protection),
secrets, roles, organization roles and permissions, every definition (tables, policies, flows, routes, buckets, mail templates,
subscriptions, webhooks, inbound hooks, schedules, connections, knowledge bases, agents), AI providers and models, the mail kit,
realtime channels, the status page, alarms, machines, API keys and sample data.

Each section takes what the matching Platform API request takes, so whatever the API accepts a blueprint can say, and a blueprint is
validated by the same request models. List sections may be written as a list or as a mapping keyed by name::

    tables:                      # same as  tables: [{name: orders, fields: [...]}]
      orders:
        fields: [...]
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from pawabase_server.routes.platform.definitions import KINDS

FORMAT_VERSION = 2

#: Definition sections: the blueprint's name for each, the Platform API's path, and the field that names an item.
DEFINITIONS = (
    ("schemas", "schemas", "name"),
    ("policies", "policies", "name"),
    ("tables", "resources", "name"),
    ("mail_templates", "mail-templates", "name"),
    ("flows", "flows", "name"),
    ("routes", "routes", None),
    ("buckets", "buckets", "name"),
    ("subscriptions", "subscriptions", "name"),
    ("webhooks", "webhooks", "name"),
    ("inbound_hooks", "inbound-hooks", "slug"),
    ("schedules", "schedules", "name"),
    ("connections", "connections", "name"),
    ("knowledge_bases", "knowledge-bases", "name"),
    ("agents", "agents", "name"),
)
#: Other names a section may go by.
ALIASES = {
    "resources": "tables",
    "mail-templates": "mail_templates",
    "inbound-hooks": "inbound_hooks",
    "knowledge-bases": "knowledge_bases",
}

#: Sections that are not definitions, with the field that names an item when written as a mapping.
OTHER = {
    "blueprint": None, "name": None, "description": None, "version": None, "environments": None, "variables": None,
    "settings": None, "infra": None, "auth": None, "secrets": None, "roles": "name", "org_roles": "key", "org_permissions": "key",
    "ai": None, "mail": None, "realtime_channels": "pattern", "status_page": None, "alarms": "name", "machines": "name",
    "keys": "name", "data": None,
}  # fmt: skip

KIND_BY_PATH = {kind["path"]: kind for kind in KINDS}
NAME = re.compile(r"^[a-z][a-z0-9_-]{0,62}$")

#: Keys whose values are credentials, wherever they sit: they belong in a variable, not in the file.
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


class BlueprintError(Exception):
    """A blueprint that can't be installed, with where (the section, item and field)."""

    def __init__(self, where: str, message: str) -> None:
        super().__init__(f"{where}: {message}")
        self.where = where
        self.message = message


def _items(section: str, value: Any, key: str | None) -> list[dict[str, Any]]:
    """A list section as a list of mappings; a mapping keyed by name becomes one, with the name put in."""
    if value is None:
        return []
    if isinstance(value, dict) and key:
        out = []
        for name, body in value.items():
            if body is None:
                body = {}
            if not isinstance(body, dict):
                raise BlueprintError(f"{section}.{name}", "should be a mapping of its settings")
            out.append({key: name, **body})
        return out
    if isinstance(value, list):
        for index, item in enumerate(value):
            if not isinstance(item, dict):
                raise BlueprintError(f"{section}[{index}]", "should be a mapping of its settings")
        return list(value)
    raise BlueprintError(section, "should be a list, or a mapping keyed by name")


@dataclass
class Document:
    """A blueprint in one shape: every list section as a list, every alias resolved."""

    name: str = ""
    description: str = ""
    version: str = ""
    environments: list[str] = field(default_factory=list)
    variables: dict[str, dict[str, Any]] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    infra: dict[str, Any] = field(default_factory=dict)
    auth: dict[str, Any] = field(default_factory=dict)
    secrets: dict[str, dict[str, Any]] = field(default_factory=dict)
    roles: list[dict[str, Any]] = field(default_factory=list)
    org_roles: list[dict[str, Any]] = field(default_factory=list)
    org_permissions: list[dict[str, Any]] = field(default_factory=list)
    definitions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)  # by API path
    ai_providers: list[dict[str, Any]] = field(default_factory=list)
    ai_models: list[dict[str, Any]] = field(default_factory=list)
    mail_kit: dict[str, Any] | None = None
    realtime_channels: list[dict[str, Any]] = field(default_factory=list)
    status_page: dict[str, Any] | None = None
    alarms: list[dict[str, Any]] = field(default_factory=list)
    machines: list[dict[str, Any]] = field(default_factory=list)
    keys: list[dict[str, Any]] = field(default_factory=list)
    data: dict[str, list[dict[str, Any]]] = field(default_factory=dict)

    def counts(self) -> dict[str, int]:
        out = {section: len(self.definitions.get(path, [])) for section, path, _ in DEFINITIONS}
        out.update(
            secrets=len(self.secrets), roles=len(self.roles), org_roles=len(self.org_roles), org_permissions=len(self.org_permissions),
            ai_providers=len(self.ai_providers), ai_models=len(self.ai_models), realtime_channels=len(self.realtime_channels),
            alarms=len(self.alarms), machines=len(self.machines), keys=len(self.keys), data_rows=sum(len(r) for r in self.data.values()),
        )  # fmt: skip
        return {k: v for k, v in out.items() if v}


def read(raw: dict[str, Any]) -> Document:
    """Check a loaded blueprint's shape and bring it to one form. Raises :class:`BlueprintError` on the first problem."""
    raw = {ALIASES.get(k, k): v for k, v in raw.items()}
    version = raw.get("blueprint")
    if version != FORMAT_VERSION:
        raise BlueprintError(
            "blueprint",
            f"start the file with `blueprint: {FORMAT_VERSION}` (this server reads format {FORMAT_VERSION})",
        )
    known = {section for section, _, _ in DEFINITIONS} | set(OTHER)
    unknown = sorted(set(raw) - known)
    if unknown:
        raise BlueprintError(
            unknown[0],
            f"is not a blueprint section (sections: {', '.join(sorted(known - {'blueprint'}))})",
        )

    doc = Document(
        name=str(raw.get("name") or ""),
        description=str(raw.get("description") or ""),
        version=str(raw.get("version") or ""),
    )
    envs = raw.get("environments") or []
    if isinstance(envs, str):
        envs = [envs]
    if not isinstance(envs, list) or not all(isinstance(e, str) and NAME.match(e) for e in envs):
        raise BlueprintError(
            "environments", "a list of environment names (lowercase letters, digits, - and _)"
        )
    doc.environments = list(dict.fromkeys(envs))

    variables = raw.get("variables") or {}
    if isinstance(variables, list):
        variables = {
            v if isinstance(v, str) else v.get("name"): ({} if isinstance(v, str) else v)
            for v in variables
        }
    if not isinstance(variables, dict):
        raise BlueprintError("variables", "a mapping of NAME: {description, secret, default}")
    for name, spec in variables.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
            raise BlueprintError(f"variables.{name}", "names are letters, digits and _")
        if spec is not None and not isinstance(spec, dict):
            raise BlueprintError(
                f"variables.{name}", "should be a mapping (description, secret, default)"
            )
        doc.variables[name] = dict(spec or {})

    for section in ("settings", "infra", "auth"):
        value = raw.get(section) or {}
        if not isinstance(value, dict):
            raise BlueprintError(section, "should be a mapping")
        setattr(doc, section, value)

    secrets = raw.get("secrets") or {}
    if isinstance(secrets, list):
        secrets = {s.get("name"): s for s in _items("secrets", secrets, None)}
    if not isinstance(secrets, dict):
        raise BlueprintError("secrets", "a mapping of NAME: value (or NAME: {value, description})")
    for name, value in secrets.items():
        spec = value if isinstance(value, dict) else {"value": value}
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", name):
            raise BlueprintError(f"secrets.{name}", "secret names are letters, digits and _")
        spec = {k: v for k, v in spec.items() if k != "name"}
        if spec.get("value") in (None, ""):
            raise BlueprintError(
                f"secrets.{name}",
                "needs a value; write ${" + name + "} to supply it when installing",
            )
        doc.secrets[name] = spec

    doc.roles = _items("roles", raw.get("roles"), "name")
    doc.org_roles = _items("org_roles", raw.get("org_roles"), "key")
    perms = raw.get("org_permissions")
    if isinstance(perms, dict):
        perms = [
            {"key": k, **(v if isinstance(v, dict) else {"description": v or ""})}
            for k, v in perms.items()
        ]
    doc.org_permissions = _items("org_permissions", perms, "key")

    for section, path, key in DEFINITIONS:
        items = _items(section, raw.get(section), key or "name")
        if items:
            doc.definitions[path] = items

    ai = raw.get("ai") or {}
    if not isinstance(ai, dict) or set(ai) - {"providers", "models"}:
        raise BlueprintError("ai", "a mapping with providers and models")
    doc.ai_providers = _items("ai.providers", ai.get("providers"), "name")
    doc.ai_models = _items("ai.models", ai.get("models"), "alias")

    mail = raw.get("mail") or {}
    if not isinstance(mail, dict) or set(mail) - {"kit"}:
        raise BlueprintError(
            "mail", "a mapping with kit (the mail designer's brand, palettes and blocks)"
        )
    doc.mail_kit = mail.get("kit")
    doc.realtime_channels = _items("realtime_channels", raw.get("realtime_channels"), "pattern")
    doc.status_page = raw.get("status_page")
    doc.alarms = _items("alarms", raw.get("alarms"), "name")
    doc.machines = _items("machines", raw.get("machines"), "name")
    doc.keys = _items("keys", raw.get("keys"), "name")

    data = raw.get("data") or {}
    if not isinstance(data, dict):
        raise BlueprintError("data", "a mapping of table name: rows")
    for name, rows in data.items():
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise BlueprintError(
                f"data.{name}",
                "a list of rows (write !csv data/file.csv or !include data/file.yml)",
            )
        doc.data[name] = rows
    return doc


# ── checking each item against the API's request models ──────────────────


def _validate(model: type[BaseModel], item: dict[str, Any], where: str) -> None:
    try:
        model.model_validate(item)
    except ValidationError as exc:
        first = exc.errors()[0]
        at = ".".join(str(part) for part in first["loc"])
        raise BlueprintError(f"{where}{'.' + at if at else ''}", first["msg"]) from exc


def check(doc: Document) -> None:
    """Every item checked against the request model the Platform API would use. Checks that need the environment (does the
    policy a table names exist?) happen while installing, in dependency order."""
    from pawabase_server.routes.identity.admin import RoleBody
    from pawabase_server.routes.identity.admin_orgs import PermissionDefinition, RoleDefinition
    from pawabase_server.routes.identity.directory import MachineCreate
    from pawabase_server.routes.platform.ai import ModelBody, ProviderBody
    from pawabase_server.routes.platform.environments import KeyCreate, SecretPut
    from pawabase_server.routes.platform.insights import AlarmBody
    from pawabase_server.routes.platform.mail import KitBody
    from pawabase_server.routes.platform.realtime_channels import ChannelBody
    from pawabase_server.routes.platform.status import PageBody

    def label(item: dict[str, Any], *keys: str) -> str:
        return next((str(item[k]) for k in keys if item.get(k)), "")

    for section, path, key in DEFINITIONS:
        kind = KIND_BY_PATH[path]
        for index, item in enumerate(doc.definitions.get(path, [])):
            name = label(item, key or "name", "path")
            _validate(kind["body"], item, f"{section}[{name or index}]")
    for name, spec in doc.secrets.items():
        _validate(
            SecretPut,
            {"value": "x", **{k: v for k, v in spec.items() if k != "value"}},
            f"secrets.{name}",
        )
    for index, item in enumerate(doc.roles):
        _validate(RoleBody, item, f"roles[{label(item, 'name') or index}]")
    for index, item in enumerate(doc.org_roles):
        _validate(
            RoleDefinition,
            {k: v for k, v in item.items() if k != "key"},
            f"org_roles[{label(item, 'key') or index}]",
        )
    for index, item in enumerate(doc.org_permissions):
        _validate(
            PermissionDefinition,
            {k: v for k, v in item.items() if k != "key"},
            f"org_permissions[{label(item, 'key') or index}]",
        )
    for index, item in enumerate(doc.ai_providers):
        _validate(ProviderBody, item, f"ai.providers[{label(item, 'name') or index}]")
    for index, item in enumerate(doc.ai_models):
        _validate(ModelBody, item, f"ai.models[{label(item, 'alias') or index}]")
    if doc.mail_kit is not None:
        _validate(KitBody, doc.mail_kit, "mail.kit")
    for index, item in enumerate(doc.realtime_channels):
        _validate(ChannelBody, item, f"realtime_channels[{label(item, 'pattern') or index}]")
    if doc.status_page is not None:
        _validate(PageBody, doc.status_page, "status_page")
    for index, item in enumerate(doc.alarms):
        _validate(AlarmBody, item, f"alarms[{label(item, 'name') or index}]")
    for index, item in enumerate(doc.machines):
        _validate(MachineCreate, item, f"machines[{label(item, 'name') or index}]")
    for index, item in enumerate(doc.keys):
        _validate(
            KeyCreate,
            {k: v for k, v in item.items() if k != "environments"},
            f"keys[{label(item, 'name') or index}]",
        )
    names = [item.get("name") for item in doc.definitions.get("resources", [])]
    for table in doc.data:
        if table not in names:
            raise BlueprintError(f"data.{table}", "has no table of that name in the blueprint")


#: Prefixes real keys start with.
KEY_PREFIXES = (
    "sk_",
    "pk_live",
    "rk_",
    "ghp_",
    "gho_",
    "github_pat_",
    "xox",
    "AKIA",
    "AIza",
    "eyJ",
    "sk-",
    "whsec_",
    "pb_sk",
    "SG.",
)


def looks_secret(value: str) -> bool:
    """Whether a value reads like a credential: not a template or reference, no spaces, long, and a known key prefix or a mix of
    letters and digits. A field name alone (``token``, ``key``) is not enough: flows pass ``{{ steps.cart.output.token }}`` and themes
    name colours ``key: accent``."""
    text = value.strip()
    if "{{" in text or text.startswith(("$", "<")) or any(c.isspace() for c in text):
        return False
    if text.startswith(KEY_PREFIXES):
        return len(text) >= 12
    return len(text) >= 20 and any(c.isdigit() for c in text) and any(c.isalpha() for c in text)


def inline_credentials(value: Any, where: str = "") -> list[str]:
    """Where credentials are written into the file itself rather than given as ``${VARIABLES}``."""
    found: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            at = f"{where}.{key}" if where else str(key)
            if (
                isinstance(item, str)
                and item
                and "${" not in item
                and key not in NOT_CREDENTIAL
                and CREDENTIAL.search(str(key))
                and looks_secret(item)
            ):
                found.append(at)
            else:
                found += inline_credentials(item, at)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found += inline_credentials(item, f"{where}[{index}]")
    return found
