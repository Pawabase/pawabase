"""Exporting an environment as a blueprint bundle: ``blueprint.yml`` and a file per concern.

The bundle never holds a credential. Sign-in provider secrets, AI provider keys and secret values are written as ``${VARIABLES}``,
declared in ``blueprint.yml`` so whoever installs it knows what to supply. Infrastructure (database, storage, mail servers) belongs
to the deployment and is left out; so are users, sessions and API keys.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import yaml
from pydantic import BaseModel

from pawabase_server.blueprints.bundle import Bundle
from pawabase_server.blueprints.document import (
    CREDENTIAL,
    DEFINITIONS,
    FORMAT_VERSION,
    NOT_CREDENTIAL,
)
from pawabase_server.core.clients import ServiceClient, ServiceError
from pawabase_server.environments import blueprints as legacy
from pawabase_server.identity.org_access import BUILTIN_ROLES

if TYPE_CHECKING:
    from pawabase_server.db.models import Environment
    from pawabase_server.platform import Platform

#: Which file each definition section goes in. Flows and mail templates get a file each.
FILES = {
    "schemas": "tables.yml", "tables": "tables.yml", "policies": "access.yml", "routes": "api.yml", "buckets": "storage.yml",
    "subscriptions": "events.yml", "webhooks": "events.yml", "inbound_hooks": "events.yml", "schedules": "events.yml",
    "connections": "ai.yml", "knowledge_bases": "ai.yml", "agents": "ai.yml",
}  # fmt: skip


class _File:
    def __init__(self, path: str) -> None:
        self.path = path


class _Dumper(yaml.SafeDumper):
    pass


def _str(dumper: yaml.SafeDumper, value: str) -> yaml.Node:
    style = "|" if "\n" in value else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


_Dumper.add_representer(str, _str)
_Dumper.add_representer(_File, lambda dumper, ref: dumper.represent_scalar("!file", ref.path))


def dump(value: Any) -> str:
    return yaml.dump(value, Dumper=_Dumper, sort_keys=False, allow_unicode=True, width=120)


def _variable(path: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", path.upper()).strip("_")


def _scrub(value: Any, path: str, variables: dict[str, dict[str, Any]]) -> Any:
    """*value* with every credential replaced by a ``${VARIABLE}``, declared in *variables*."""
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            here = f"{path}_{key}"
            if (
                isinstance(item, str)
                and item
                and str(key) not in NOT_CREDENTIAL
                and CREDENTIAL.search(str(key))
            ):
                name = _variable(here)
                variables[name] = {
                    "description": f"{here.replace('_', ' ').strip()} (a credential)",
                    "secret": True,
                }
                out[key] = "${" + name + "}"
            else:
                out[key] = _scrub(item, here, variables)
        return out
    if isinstance(value, list):
        return [_scrub(item, f"{path}_{i}", variables) for i, item in enumerate(value)]
    return value


def _fields(model: type[BaseModel], item: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in item.items() if k in model.model_fields}


async def _get(client: ServiceClient, path: str) -> Any:
    try:
        return await client.request("GET", f"/platform/v1{path}")
    except ServiceError:
        return None


def _rows(answer: Any) -> list[dict[str, Any]]:
    if isinstance(answer, dict):
        answer = answer.get("data", answer.get("items", []))
    return [row for row in answer or [] if isinstance(row, dict)]


async def export_bundle(
    platform: Platform, environment: Environment, *, include_data: bool = False, max_rows: int = 200
) -> Bundle:
    from pawabase_server.routes.platform.ai import ModelBody, ProviderBody
    from pawabase_server.routes.platform.insights import AlarmBody
    from pawabase_server.routes.platform.mail import KitBody
    from pawabase_server.routes.platform.realtime_channels import ChannelBody
    from pawabase_server.routes.platform.status import PageBody

    env = environment.name
    base = await legacy.export_environment(
        platform, environment, include_data=include_data, max_rows=max_rows
    )
    variables: dict[str, dict[str, Any]] = {}
    files: dict[str, dict[str, Any]] = {}
    extra: dict[str, str] = {}

    def put(path: str, section: str, value: Any) -> None:
        if value in (None, {}, []):
            return
        part = files.setdefault(path, {})
        if isinstance(value, list):
            part.setdefault(section, []).extend(value)
        else:
            part[section] = value

    put("settings.yml", "settings", base["settings"])
    put("auth.yml", "auth", _scrub(environment.auth or {}, "auth", variables))
    put("access.yml", "roles", base["roles"])

    client = ServiceClient(
        "http://blueprint.internal",
        secret=platform.settings.internal_secret,
        issuer="blueprint",
        app=platform.app,
        timeout=60,
    )
    try:
        secrets = _rows(await _get(client, f"/envs/{env}/secrets"))
        if secrets:
            block: dict[str, Any] = {}
            for row in secrets:
                name = row.get("name")
                if not name:
                    continue
                variables[name] = {
                    "description": row.get("description") or f"the {name} secret",
                    "secret": True,
                }
                block[name] = {
                    "value": "${" + name + "}",
                    **({"description": row["description"]} if row.get("description") else {}),
                }
            put("secrets.yml", "secrets", block)

        perms = _rows(await _get(client, f"/envs/{env}/auth/org-permissions"))
        put(
            "access.yml",
            "org_permissions",
            {
                p["key"]: p.get("description", "")
                for p in perms
                if p.get("key") and not p.get("system")
            },
        )
        roles = _rows(await _get(client, f"/envs/{env}/auth/org-roles"))
        put(
            "access.yml",
            "org_roles",
            [
                {
                    "key": r["key"],
                    "name": r.get("name") or r["key"],
                    "description": r.get("description", ""),
                    "permissions": r.get("permissions", []),
                }
                for r in roles
                if r.get("key") and r["key"] not in BUILTIN_ROLES
            ],
        )

        providers = []
        for row in _rows(await _get(client, f"/envs/{env}/ai/providers")):
            body = _fields(ProviderBody, row)
            name = _variable(f"ai_{row.get('name')}_key")
            variables[name] = {
                "description": f"the API key for the {row.get('name')} AI provider",
                "secret": True,
            }
            providers.append({**body, "key": "${" + name + "}"})
        models = [
            _fields(ModelBody, row) for row in _rows(await _get(client, f"/envs/{env}/ai/models"))
        ]
        if providers or models:
            put(
                "ai.yml",
                "ai",
                {
                    **({"providers": providers} if providers else {}),
                    **({"models": models} if models else {}),
                },
            )

        kit = await _get(client, f"/envs/{env}/mail/kit")
        if isinstance(kit, dict) and any(kit.get(k) for k in KitBody.model_fields):
            put("mail/kit.yml", "mail", {"kit": _fields(KitBody, kit)})
        put(
            "realtime.yml",
            "realtime_channels",
            [
                _fields(ChannelBody, r)
                for r in _rows(await _get(client, f"/envs/{env}/realtime-channels"))
            ],
        )
        page = await _get(client, f"/envs/{env}/status-page")
        if isinstance(page, dict) and page.get("enabled"):
            put("operations.yml", "status_page", _fields(PageBody, page))
        put(
            "operations.yml",
            "alarms",
            [_fields(AlarmBody, r) for r in _rows(await _get(client, f"/envs/{env}/alarms"))],
        )
    finally:
        await client.close()

    for section, path, _key in DEFINITIONS:
        items = base["definitions"].get(path) or []
        if not items:
            continue
        if section == "flows":
            for flow in items:
                put(f"flows/{flow['name']}.yml", "flows", [flow])
        elif section == "mail_templates":
            for template in items:
                body = dict(template)
                for field in ("html", "text"):
                    if isinstance(body.get(field), str) and len(body[field]) > 120:
                        target = f"{template['name']}.{'html' if field == 'html' else 'txt'}"
                        extra[f"mail/{target}"] = body[field]
                        body[field] = _File(target)
                put(f"mail/{template['name']}.yml", "mail_templates", [body])
        else:
            put(FILES[section], section, items)

    for table, rows in (base.get("data") or {}).items():
        put(f"data/{table}.yml", "data", {table: rows})

    root: dict[str, Any] = {
        "blueprint": FORMAT_VERSION,
        "name": base.get("name") or env,
        "description": f"Exported from the {env} environment.",
    }
    if variables:
        root["variables"] = dict(sorted(variables.items()))
    order = [
        "settings.yml",
        "auth.yml",
        "secrets.yml",
        "access.yml",
        "tables.yml",
        "ai.yml",
        "api.yml",
        "storage.yml",
        "events.yml",
        "realtime.yml",
        "operations.yml",
    ]
    includes = [p for p in order if p in files]
    if any(p.startswith("flows/") for p in files):
        includes.append("flows/*.yml")
    if any(p.startswith("mail/") for p in files):
        includes.append("mail/*.yml")
    if any(p.startswith("data/") for p in files):
        includes.append("data/*.yml")
    root["include"] = includes

    out: dict[str, str] = {
        "blueprint.yml": "# A Pawabase blueprint. Install it to build this app in a new environment.\n"
        + dump(root)
    }
    for path, content in files.items():
        out[path] = dump(content)
    out.update(extra)
    return Bundle.from_files(out)
