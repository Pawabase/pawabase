"""Another environment's definitions, frozen and served as ``/rest/<name>`` next to the live ``v1``, over this environment's tables.

Two versions share one set of tables, so a version can only be released when it needs nothing but additions to them: new tables, new columns,
new indexes. A change that would rename, retype or drop something the live definitions use is refused, and says which. Columns the new version
no longer mentions are left where they are. tablo and hustl serve a version; they read it here.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from nesto.container import Nesto
from nesto.control.definitions import copying
from nesto.control.environments.models import ReleasedVersion

logger = logging.getLogger("nesto.control.versions")
#: ``v1`` is the live definitions and cannot be released over; any other number can.
NAME = re.compile(r"^v([2-9]|[1-9][0-9]+)$")
#: The kinds a version freezes, with what Studio calls them.
LABELS = {
    "resources": "Tables",
    "routes": "Routes",
    "flows": "Flows",
    "schemas": "Schemas",
    "transformers": "Transformers",
    "policies": "Policies",
    "buckets": "Buckets",
    "mail_templates": "Mail templates",
    "subscriptions": "Event subscriptions",
    "webhooks": "Webhooks",
    "inbound_hooks": "Inbound hooks",
    "schedules": "Schedules",
}
FROZEN = [kind for kind in copying.KINDS if kind in LABELS or kind == copying.CODE_FILES]


async def definitions_of(n: Nesto, env: str) -> copying.Rowset:
    return await copying.read(n, env, include=FROZEN)


async def freeze(n: Nesto, env: str) -> dict[str, Any]:
    """*env*'s definitions as a version keeps them. Signing secrets are sealed with nesto's key and only ever opened to restore."""
    secrets = await copying.hook_secrets(n, env)
    return {
        "definitions": await definitions_of(n, env),
        "secrets": {kind: {name: n.keys.box.seal(value) for name, value in held.items()} for kind, held in secrets.items()},
    }


def frozen_secrets(n: Nesto, snapshot: dict[str, Any]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for kind, held in (snapshot.get("secrets") or {}).items():
        for name, sealed in held.items():
            try:
                out.setdefault(kind, {})[name] = n.keys.box.open(sealed)
            except Exception:  # noqa: BLE001 - sealed under another key: the hook gets a new secret
                logger.warning("the signing secret of %s %r in a version can't be opened", kind, name)
    return out


def view(item: ReleasedVersion) -> dict[str, Any]:
    definitions = item.snapshot.get("definitions") or {}
    return {
        "name": item.name,
        "status": item.status,
        "live": False,
        "from_env": item.source_env,
        "notes": item.notes,
        "created_by": item.created_by,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "retired_at": item.retired_at.isoformat() if item.retired_at else None,
        "resources": len(definitions.get("resources", [])),
        "routes": len(definitions.get("routes", [])),
    }


def served(item: ReleasedVersion) -> dict[str, Any]:
    """What tablo and hustl need to serve it."""
    return {"name": item.name, "status": item.status, "definitions": item.snapshot.get("definitions") or {}}


def _names(definitions: copying.Rowset, kind: str) -> set[str]:
    return {copying.label(kind, row) for row in definitions.get(kind, [])}


def names_changed(live: copying.Rowset, frozen: copying.Rowset) -> dict[str, list[str]]:
    """What the new version adds to, and leaves out of, the live definitions (names only)."""
    return {
        "resources_added": sorted(_names(frozen, "resources") - _names(live, "resources")),
        "resources_left_out": sorted(_names(live, "resources") - _names(frozen, "resources")),
        "routes_added": sorted(_names(frozen, "routes") - _names(live, "routes")),
        "routes_left_out": sorted(_names(live, "routes") - _names(frozen, "routes")),
    }


def restore_diff(live: copying.Rowset, frozen: copying.Rowset) -> list[dict[str, Any]]:
    """What restoring *frozen* over *live* does, kind by kind: what comes back (in the version, not live), what goes (live, not in the
    version), what changes and in which fields, and how much stays as it is. Only kinds with a difference are listed."""
    out = []
    for kind, label in LABELS.items():
        now = {copying.label(kind, row): row for row in live.get(kind, [])}
        then = {copying.label(kind, row): row for row in frozen.get(kind, [])}
        changed = []
        for name in sorted(set(now) & set(then)):
            fields = sorted(k for k in set(now[name]) | set(then[name]) if k not in copying.SKIP and now[name].get(k) != then[name].get(k))
            if fields:
                changed.append({"name": name, "fields": fields})
        added, removed = sorted(set(then) - set(now)), sorted(set(now) - set(then))
        if added or removed or changed:
            out.append(
                {
                    "kind": kind,
                    "label": label,
                    "added": added,
                    "removed": removed,
                    "changed": changed,
                    "unchanged": len(set(now) & set(then)) - len(changed),
                }
            )
    return out


async def restore(n: Nesto, env: str, snapshot: dict[str, Any]) -> None:
    """Make *snapshot*'s definitions *env*'s live ones. No table is touched."""
    live = await definitions_of(n, env)
    wanted = {kind: rows for kind, rows in (snapshot.get("definitions") or {}).items() if kind in copying.KINDS}
    await copying.write(n, env, wanted, live, secrets=frozen_secrets(n, snapshot), had=await copying.hook_secrets(n, env), remove=True)
