"""Drift: where a table in the database no longer matches the resource that defines it.

``data.schema.status`` reads one resource's table against its definition. This module reads them all, for the places that need the
answer in a sentence: the advisor (notifications), the sidebar's marker on Migrations, and the check after a restore.

* ``pending``: the definition asks for something the table doesn't have yet (a new column, an index): a migration is ready to run.
* ``missing``: the table itself is gone.
* ``review``: the planned change would drop or rewrite something, so it needs a person.
* ``external``: the table was changed in the database, outside Pawabase, since its last migration.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from pawabase_server.data import schema

logger = logging.getLogger("pawabase.drift")

#: How long a reading is kept: the advisor and the sidebar both ask every minute or so, and a reading opens every table.
TTL = 45.0
_seen: dict[str, tuple[float, dict[str, Any]]] = {}


def forget(env: str) -> None:
    """Drop the kept reading, after something that changes tables (a migration, a restore)."""
    _seen.pop(env, None)


async def scan(platform: Any, env: str, *, fresh: bool = False) -> dict[str, Any]:
    """Every resource of the environment against its table: the names in each state, and a one-line total."""
    kept = _seen.get(env)
    if kept and not fresh and time.monotonic() - kept[0] < TTL:
        return kept[1]
    state = await platform.state(env)
    source = await state.source()
    groups: dict[str, list[str]] = {
        "pending": [],
        "missing": [],
        "review": [],
        "external": [],
        "in_sync": [],
    }
    unreadable: list[str] = []
    for name in sorted(state.specs):
        try:
            report = await schema.status(env, source, (await state.store(name)).spec)
        except Exception as error:  # noqa: BLE001 - one table that can't be read must not hide the rest
            logger.warning("drift: could not read %s in %s: %s", name, env, error)
            unreadable.append(name)
            continue
        group = {"no_table": "missing", "dropped": "in_sync"}.get(report["state"], report["state"])
        groups.setdefault(group, []).append(name)
    result = {
        **groups,
        "unreadable": unreadable,
        "total": len(state.specs),
        "drifted": sum(len(groups[key]) for key in ("pending", "missing", "review", "external")),
    }
    _seen[env] = (time.monotonic(), result)
    return result


async def heal(platform: Any, env: str, *, actor: str, origin: str) -> dict[str, Any]:
    """Run the migrations that are safe (new columns, missing tables, indexes) and say what is left for a person.

    Nothing that drops or rewrites is run, and a change made outside Pawabase is only reported: it is the person's to accept or undo.
    """
    before = await scan(platform, env, fresh=True)
    state = await platform.state(env)
    source = await state.source()
    migrated: list[str] = []
    failed: dict[str, str] = {}
    for name in before["pending"] + before["missing"]:
        try:
            done = await schema.apply(
                env, source, (await state.store(name)).spec, actor=actor, origin=origin
            )
        except Exception as error:  # noqa: BLE001 - recorded, and the rest still run
            failed[name] = str(error)[:200]
            continue
        if done is not None:
            migrated.append(name)
    forget(env)
    after = await scan(platform, env, fresh=True)
    return {
        "migrated": migrated,
        "failed": failed,
        "review": after["review"],
        "external": after["external"],
        "in_sync": len(after["in_sync"]),
        "total": after["total"],
    }
