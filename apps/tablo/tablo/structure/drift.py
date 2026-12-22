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

from tablo.structure import schema

logger = logging.getLogger("pawabase.drift")

#: The reading is kept until the database says a table changed (see ``structure/watch.py``). This only bounds how long a missed message could matter.
TTL = 600.0
_seen: tuple[float, dict[str, Any]] | None = None
#: What each resource's table was last found to be, so a change to one table reads that table and not all of them.
_groups: dict[str, str] = {}
_unreadable: set[str] = set()


def forget() -> None:
    """Drop everything kept: after something that can change any table (a restore, a changed definition)."""
    global _seen
    _seen = None
    _groups.clear()
    _unreadable.clear()


def touch(tables: set[str]) -> None:
    """The database changed these tables (bare names): read them again next time, and nothing else."""
    global _seen
    _seen = None
    for name in [n for n, table in _tables.items() if table in tables]:
        _groups.pop(name, None)
        _unreadable.discard(name)


#: Resource name to its table, as of the last reading.
_tables: dict[str, str] = {}


async def scan(platform: Any, *, fresh: bool = False) -> dict[str, Any]:
    """Every resource against its table: the names in each state, and a one-line total."""
    global _seen
    if _seen and not fresh and time.monotonic() - _seen[0] < TTL:
        return _seen[1]
    state = await platform.state()
    source = await state.source()
    groups: dict[str, list[str]] = {
        "pending": [],
        "missing": [],
        "review": [],
        "external": [],
        "in_sync": [],
    }
    unreadable: list[str] = []
    for gone in set(_groups) - set(state.specs):
        _groups.pop(gone, None)
        _tables.pop(gone, None)
    for name in sorted(state.specs):
        if name in _groups:
            groups.setdefault(_groups[name], []).append(name)
            continue
        try:
            spec = (await state.store(name)).spec
            report = await schema.status(source, spec)
        except Exception as error:  # noqa: BLE001 - one table that can't be read must not hide the rest
            logger.warning("drift: could not read %s: %s", name, error)
            unreadable.append(name)
            continue
        group = {"no_table": "missing", "dropped": "in_sync"}.get(report["state"], report["state"])
        _groups[name] = group
        _tables[name] = spec.table
        groups.setdefault(group, []).append(name)
    result = {
        **groups,
        "unreadable": unreadable,
        "total": len(state.specs),
        "drifted": sum(len(groups[key]) for key in ("pending", "missing", "review", "external")),
    }
    _seen = (time.monotonic(), result)
    return result


async def heal(platform: Any, *, actor: str, origin: str) -> dict[str, Any]:
    """Run the migrations that are safe (new columns, missing tables, indexes) and say what is left for a person.

    Nothing that drops or rewrites is run, and a change made outside Pawabase is only reported: it is the person's to accept or undo.
    """
    before = await scan(platform, fresh=True)
    state = await platform.state()
    source = await state.source()
    migrated: list[str] = []
    failed: dict[str, str] = {}
    for name in before["pending"] + before["missing"]:
        try:
            done = await schema.apply(
                source, (await state.store(name)).spec, actor=actor, origin=origin
            )
        except Exception as error:  # noqa: BLE001 - recorded, and the rest still run
            failed[name] = str(error)[:200]
            continue
        if done is not None:
            migrated.append(name)
    forget()
    after = await scan(platform, fresh=True)
    return {
        "migrated": migrated,
        "failed": failed,
        "review": after["review"],
        "external": after["external"],
        "in_sync": len(after["in_sync"]),
        "total": after["total"],
    }
