"""The environments there are, and each one's settings and limits: kessi's registry, read from Redis and asked over HTTP without it."""

from __future__ import annotations

import json
import logging
from typing import Any

from sillo.exceptions import HTTPException

from nesto.container import Nesto

logger = logging.getLogger("nesto.observe")

REGISTRY = "pawabase:environments"


async def environments(n: Nesto) -> dict[str, dict[str, Any]]:
    """``{name: {"default": bool, "settings": {…}}}``, by name. Empty when neither Redis nor kessi answers."""
    if n.redis is not None:
        try:
            found = await n.redis.hgetall(REGISTRY)
            if found:
                return {name: json.loads(found[name]) for name in sorted(found)}
        except Exception as exc:  # noqa: BLE001 - Redis away: ask kessi
            logger.warning("could not read the registry: %s", exc)
    try:
        reply = await n.call("kessi", "GET", "/platform/v1/envs", env="")
        reply.raise_for_status()
        rows = reply.json()["data"]
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not ask kessi for the environments: %s", exc)
        return {}
    return {row["name"]: {"default": bool(row.get("is_default")), "settings": row.get("settings") or {}} for row in sorted(rows, key=lambda r: r["name"])}


async def default_environment(n: Nesto) -> str | None:
    found = await environments(n)
    return next((name for name, row in found.items() if row.get("default")), next(iter(found), None))


async def limits(n: Nesto, env: str) -> dict[str, Any]:
    """The project's plan limits. A limit that is absent does not apply."""
    row = (await environments(n)).get(env) or {}
    return (row.get("settings") or {}).get("project_limits") or {}


def allowance(limits: dict[str, Any] | None, name: str) -> int:
    """The limit *name*, or 0 (unlimited). Malformed values count as unlimited and are logged, never raised."""
    value = (limits or {}).get(name) or 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        logger.error("ignoring invalid project limit %s=%r", name, value)
        return 0
    return value


async def known(n: Nesto, env: str) -> dict[str, Any]:
    """The environment's registry row, or 404 as the old server answered. An empty registry (kessi away) refuses nothing."""
    found = await environments(n)
    if found and env not in found:
        raise HTTPException(status_code=404, detail=f"no environment {env!r}")
    return found.get(env) or {}
