"""Deploy previews: an environment copied from another to try a change in, with keys of its own, removed when it expires."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from nesto.container import Nesto
from nesto.control.definitions import copying
from nesto.control.environments import registry
from nesto.control.environments.models import Preview
from nesto.control.services import ServiceError, services_of

logger = logging.getLogger("nesto.control.previews")
SWEEP_SECONDS = 60


async def create(
    n: Nesto, source: dict[str, Any], name: str, *, hours: int, auth: dict[str, Any], settings: dict[str, Any] | None
) -> dict[str, Any]:
    """Make it, give it its keys, copy *source*'s definitions. One that can't be finished is removed."""
    origin = source["name"]
    expires = datetime.now(UTC) + timedelta(hours=hours)
    made = await registry.create(
        n, name, env=origin, auth=auth, settings={**(source.get("settings") or {}), **(settings or {}), "public_docs": False}, default_keys=False
    )
    row = await Preview.create(env=name, source=origin, expires_at=expires)
    try:
        # A preview's keys reach the preview only, and expire with it.
        keys = {}
        for role in ("publishable", "secret"):
            body = {"name": f"Preview {role} key", "role": role, "environments": [name], "expires_at": expires.isoformat()}
            keys[role] = (await services_of(n).call("POST", f"/platform/v1/envs/{name}/keys", env=name, json=body))["key"]
        copied = await copying.copy_environment(n, origin, name)
    except Exception:
        await remove(n, row)
        raise
    made.pop("keys", None)
    return {**made, "preview_source": origin, "preview_expires_at": expires.isoformat(), "keys": keys, "copied": copied}


async def remove(n: Nesto, row: Preview) -> None:
    await registry.delete(n, row.env)
    await row.delete()


async def expire(n: Nesto) -> list[str]:
    """Remove every preview past its time. Returns their names."""
    gone = []
    for row in await Preview.filter(expires_at__lte=datetime.now(UTC)):
        try:
            await remove(n, row)
        except ServiceError:
            continue  # kessi can't be reached: the next sweep tries again
        gone.append(row.env)
        logger.info("expired deploy preview %s", row.env)
    return gone


async def sweep(n: Nesto) -> None:
    while True:
        try:
            await n.in_db(lambda: expire(n))
        except Exception:
            logger.exception("removing expired previews failed")
        await asyncio.sleep(SWEEP_SECONDS)
