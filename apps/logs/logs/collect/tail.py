"""The front door's access log, read as it grows. Every line becomes a request row and moves the totals.

The place reached is kept in ``tail_state`` together with the rows, so a restart goes on where it stopped and never counts a line twice. When the
file has grown past the limit and everything in it has been read, it is emptied (the front door only appends, so it carries on at the start).
"""

from __future__ import annotations

import asyncio
import contextlib
import glob
import logging
import os

import asyncpg

from logs.collect import edge
from logs.collect.live import Hub
from logs.settings import Settings

logger = logging.getLogger("logs.tail")
NAME = "front"
CHUNK = 4 * 1024 * 1024
PAUSE = 1.5


def grown(pattern: str) -> list[tuple[int, int]]:
    """Which files *pattern* names and how long they are: the same answer twice means nothing was written in between."""
    found = []
    for path in sorted(glob.glob(pattern)):
        with contextlib.suppress(FileNotFoundError):
            info = os.stat(path)
            found.append((info.st_ino, info.st_size))
    return found


async def step(pool: asyncpg.Pool, hub: Hub, settings: Settings) -> bool:
    """Read what has been added since last time. ``True`` when there may be more waiting."""
    try:
        info = os.stat(settings.access_log)
    except FileNotFoundError:
        return False
    at = await edge.position(pool, NAME)
    offset = at["off"] if at and at["inode"] == info.st_ino else 0
    if at and at["inode"] == info.st_ino and info.st_size < offset:  # emptied or replaced: start again
        await pool.execute("DELETE FROM tail_state WHERE file = $1", NAME)
        offset = 0
    if info.st_size <= offset:
        if offset and info.st_size >= settings.access_log_max_mb * 1024 * 1024:
            await empty(pool, settings.access_log)
        return False
    with open(settings.access_log, "rb") as handle:
        handle.seek(offset)
        data = handle.read(CHUNK)
    cut = data.rfind(b"\n") + 1
    if not cut:  # a line still being written
        return False
    await edge.receive(pool, hub, settings, NAME, info.st_ino, offset, offset + cut, data[:cut].splitlines())
    return info.st_size > offset + cut


async def empty(pool: asyncpg.Pool, path: str) -> None:
    try:
        async with pool.acquire() as conn, conn.transaction():
            await conn.execute("DELETE FROM tail_state WHERE file = $1", NAME)
            with open(path, "r+b") as handle:
                handle.truncate(0)
    except OSError as error:
        logger.warning("could not empty %s: %s", path, error)


async def run(pool: asyncpg.Pool, hub: Hub, settings: Settings) -> None:
    if not settings.access_log:
        return
    seen = None
    while True:
        try:
            now = grown(settings.access_log)
            if now != seen:  # an instance nobody is using asks the database nothing
                while await step(pool, hub, settings):
                    pass
                seen = now
        except Exception:  # noqa: BLE001 - try again next round
            logger.exception("reading the access log failed")
        await asyncio.sleep(PAUSE)
