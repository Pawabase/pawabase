"""Pointing a plane at the new place once its data is there: its ``.env``, and the project database bindings stored in its database.

Only the keys that name what moved are changed: a database move rewrites the database addresses (never Redis or storage, which may sit
on the same old host), a storage move the storage settings. Each rewrite returns the changed keys so the caller can say what it did.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pawabase_server.plane.pg import swap_host

#: Keys holding database addresses, rewritten by a database move.
DATABASE_KEYS = (
    "PAWABASE_DATABASE_URL",
    "PAWABASE_DEFAULT_DATA_URL",
    "PAWABASE_AGENT_ADMIN_DATABASE_URL",
    "PAWABASE_AGENT_DATABASES",
)
#: An environment's own data address (``PAWABASE_<ENV>_DATA_URL``), also a database address.
ENV_DATA_URL = re.compile(r"^PAWABASE_[A-Z0-9_]+_DATA_URL$")
#: Storage settings, rewritten by a storage move: the plane's own, and the agent's (it makes project buckets).
STORAGE_KEYS = {
    "endpoint": ("PAWABASE_STORAGE_ENDPOINT", "PAWABASE_AGENT_S3_ENDPOINT"),
    "access_key": ("PAWABASE_STORAGE_ACCESS_KEY", "PAWABASE_AGENT_S3_ACCESS_KEY"),
    "secret_key": ("PAWABASE_STORAGE_SECRET_KEY", "PAWABASE_AGENT_S3_SECRET_KEY"),
    "region": ("PAWABASE_STORAGE_REGION",),
    "path_style": ("PAWABASE_STORAGE_PATH_STYLE",),
    "public_endpoint": ("PAWABASE_STORAGE_PUBLIC_ENDPOINT",),
}
LINE = re.compile(r"^(\s*(?:export\s+)?)([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


def _unquote(raw: str) -> tuple[str, str]:
    raw = raw.rstrip("\n")
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "'\"":
        return raw[1:-1], raw[0]
    return raw, ""


def _set(lines: list[str], key: str, value: str) -> bool:
    for index, line in enumerate(lines):
        match = LINE.match(line)
        if match and match.group(2) == key:
            old, quote = _unquote(match.group(3))
            if old == value:
                return False
            lines[index] = f"{match.group(1)}{key}={quote}{value}{quote}"
            return True
    lines.append(f"{key}={value}")
    return True


def read(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        match = LINE.match(line)
        if match:
            out[match.group(2)] = _unquote(match.group(3))[0]
    return out


def database_env(
    text: str,
    old_host: str,
    new_host: str,
    ports: dict[int, int] | None = None,
    *,
    extra_keys: tuple[str, ...] = (),
) -> tuple[str, list[str]]:
    """*text* (a ``.env``) with every database address on *old_host* pointed at *new_host*. Returns the new text and the keys changed."""
    lines = text.splitlines()
    changed = []
    for key, value in read(text).items():
        if key not in DATABASE_KEYS and key not in extra_keys and not ENV_DATA_URL.match(key):
            continue
        if key == "PAWABASE_AGENT_DATABASES":
            new = _swap_template(value, old_host, new_host, ports)
        else:
            new = swap_host(value, old_host, new_host, ports)
        if new != value and _set(lines, key, new):
            changed.append(key)
    return "\n".join(lines) + "\n", changed


def _swap_template(value: str, old_host: str, new_host: str, ports: dict[int, int] | None) -> str:
    """The agent's per-project address templates (JSON of ``postgres://{role}:{password}@host:port/{database}``)."""
    try:
        templates = json.loads(value)
    except ValueError:
        return value
    if not isinstance(templates, dict):
        return value
    out = {}
    for name, template in templates.items():
        if not isinstance(template, str):
            out[name] = template
            continue
        # the placeholders are not a valid URL user or path; swap with stand-ins so the address parses
        stand = (
            template.replace("{role}", "ROLE_")
            .replace("{password}", "PASSWORD_")
            .replace("{database}", "DATABASE_")
        )
        swapped = swap_host(stand, old_host, new_host, ports)
        out[name] = (
            swapped.replace("ROLE_", "{role}")
            .replace("PASSWORD_", "{password}")
            .replace("DATABASE_", "{database}")
        )
    return json.dumps(out, separators=(",", ":"))


def storage_env(text: str, values: dict[str, str]) -> tuple[str, list[str]]:
    """*text* with the storage settings in *values* (endpoint, access_key, secret_key, region, path_style, public_endpoint)."""
    lines = text.splitlines()
    present = read(text)
    changed = []
    for name, value in values.items():
        if value is None or value == "":
            continue
        for key in STORAGE_KEYS[name]:
            if key.startswith("PAWABASE_AGENT_") and key not in present:
                continue  # a plane without the agent's storage settings keeps not having them
            if _set(lines, key, value):
                changed.append(key)
    return "\n".join(lines) + "\n", changed


async def rebind_projects(
    manager: Any, old_host: str, new_host: str, ports: dict[int, int] | None = None
) -> list[str]:
    """Point every project whose stored (sealed) database address is on *old_host* at *new_host*. Addresses read from a variable
    (``env:NAME``) follow the ``.env`` instead and are left alone. Returns the projects changed."""
    from pawabase_server.db.models import Project, ProjectDatabaseBinding
    from pawabase_server.projects import refs

    changed = []
    for binding in await ProjectDatabaseBinding.all():
        if not binding.connection_ref.startswith("enc:"):
            continue
        try:
            current = refs.resolve_ref(manager.box, binding.connection_ref)
        except refs.RefError:
            continue
        moved = swap_host(current, old_host, new_host, ports)
        if moved == current:
            continue
        binding.connection_ref = refs.seal_url(manager.box, moved)
        binding.generation += 1
        await binding.save()
        project = await Project.get(id=binding.project_id)
        await manager._invalidate(project)
        changed.append(project.slug)
    return changed
