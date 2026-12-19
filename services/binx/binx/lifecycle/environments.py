"""What binx does when an environment is changed or deleted, told by kessi through the event stream."""

from __future__ import annotations

import logging
import os
import socket
from datetime import datetime
from typing import Any

from gatekit import consume

from binx.buckets.models import Bucket
from binx.container import Binx
from binx.links.models import ObjectShare
from binx.usage import quotas
from binx.usage.models import UsageCounter

logger = logging.getLogger("binx.lifecycle")


async def _empty(driver: Any, before: float | None) -> int:
    """Delete every object *driver* sees; with *before*, only those last written up to then."""
    removed = 0
    pending = [""]
    seen = {""}
    while pending:
        prefix = pending.pop()
        keys: list[str] = []
        cursor = ""
        while True:  # the whole level is read before anything is deleted, so a cursor never points into what has gone
            page = await driver.page(prefix, cursor=cursor, limit=1000)
            keys.extend(f.key for f in page.files if before is None or f.modified <= before)
            for inner in page.prefixes:
                if inner not in seen:
                    seen.add(inner)
                    pending.append(inner)
            if not page.cursor:
                break
            cursor = page.cursor
        for key in keys:
            removed += bool(await driver.delete(key))
    return removed


async def remove_environment(binx: Binx, env: str, deleted_at: datetime) -> None:
    """Delete the environment's objects, buckets and links. Safe to run again.

    When an environment of that name exists again by the time the event arrives, only what is older than the deletion goes.
    """
    if not env or env == "*":
        return
    binx.registry.forget()
    recreated = env in await binx.registry.all()
    state = await binx.states.load(env)
    removed = 0
    for driver in binx.storage.environment_drivers(state):
        removed += await _empty(driver, deleted_at.timestamp() if recreated else None)
        if driver.name == "s3":  # made for this; the in-memory ones are the live ones
            await driver.close()
    for model in (ObjectShare, Bucket):
        rows = model.filter(env=env)
        await (rows.filter(created_at__lte=deleted_at) if recreated else rows).delete()
    for name in state.buckets:
        binx.storage.variants.purge(env, name)
    await binx.states.bump(env)
    if await UsageCounter.filter(project_id=binx.settings.project_ref, metric=quotas.STORAGE).exists():
        await quotas.recount_storage(binx)
    logger.info("environment %s was deleted: removed %d objects", env, removed)


async def handle(binx: Binx, event: dict[str, Any]) -> None:
    if event["type"] == "environment.deleted":
        await binx.in_db(lambda: remove_environment(binx, event["env"], datetime.fromisoformat(event["time"])))
    elif event["type"].startswith("environment."):
        binx.registry.forget()


async def follow_events(binx: Binx) -> None:
    """Read the instance's events until cancelled."""
    if binx.redis is not None:
        await consume(binx.redis, "binx", f"{socket.gethostname()}-{os.getpid()}", lambda event: handle(binx, event))
