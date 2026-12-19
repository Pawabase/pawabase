"""Promoting: one environment's definitions into another, with the additions its tables need. Never a column or table removed."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nesto.container import Nesto
from nesto.control.definitions import copying, tables


@dataclass
class Review:
    """What promoting would do."""

    wanted: copying.Rowset
    current: copying.Rowset
    definitions: dict[str, dict[str, Any]]
    tables: list[dict[str, Any]]
    blocked: list[str]
    applying: list[tuple[dict[str, Any], list[str]]]


async def review(n: Nesto, source: str, target: str, include: list[str] | None) -> Review:
    kinds = copying.kinds_for(include)
    wanted = await copying.read(n, source, include=kinds)
    current = await copying.read(n, target, include=kinds)
    seen: list[dict[str, Any]] = []
    blocked: list[str] = []
    applying: list[tuple[dict[str, Any], list[str]]] = []
    by_name = {r["name"]: r for r in wanted.get("resources", [])}
    planned, problems = await tables.plan(n, target, list(by_name.values()))
    blocked += problems
    for table in planned:
        name, changes = table["resource"], table["changes"]
        adds = [c for c in changes if c["op"] in tables.ADDITIVE]
        held = [c for c in changes if c["op"] not in tables.ADDITIVE]
        stopped = [f"{name}: {c['blocked']}" for c in adds if c.get("blocked")]
        blocked += stopped
        if changes:
            seen.append({"resource": name, "applies": adds, "needs_review": held})
        if adds and not stopped:
            applying.append((by_name[name], [c["id"] for c in adds]))
    return Review(wanted, current, copying.difference(wanted, current), seen, blocked, applying)


async def run(n: Nesto, source: str, target: str, found: Review, *, actor: str | None) -> tuple[dict[str, int], int]:
    """Copy, then add to the tables. Returns the counts per kind and how many tables changed. Raises ``copying.Refused`` or ``ServiceError``."""
    hooks = any(found.wanted.get(kind) for kind in copying.HOOKS)
    secrets = await copying.hook_secrets(n, source) if hooks else {}
    had = await copying.hook_secrets(n, target) if hooks else {}
    copied = await copying.write(n, target, found.wanted, found.current, secrets=secrets, had=had)
    changed = sum([await tables.apply(n, target, resource, ids, origin="promote", actor=actor) for resource, ids in found.applying])
    return copied, changed
