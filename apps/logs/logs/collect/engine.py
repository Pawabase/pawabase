"""How the database engine is doing, sampled every few seconds into metrics of the source ``postgres``: connections, commits, cache hits, deadlocks.

Read from ``pg_stat_database``, which every login may read. Counters only ever grow, so the rates are the difference since the last sample.
"""

from __future__ import annotations

import asyncio
import logging
import time

import asyncpg

from logs.collect import ingest

logger = logging.getLogger("logs.engine")
EVERY = 15.0
SQL = ("SELECT numbackends, xact_commit, xact_rollback, blks_read, blks_hit, tup_returned, tup_fetched, tup_inserted, tup_updated, tup_deleted, deadlocks, temp_bytes, "
       "pg_database_size(datname) AS size FROM pg_stat_database WHERE datname = current_database()")  # fmt: skip
COUNTERS = ("xact_commit", "xact_rollback", "blks_read", "blks_hit", "tup_returned", "tup_fetched", "tup_inserted", "tup_updated", "tup_deleted", "deadlocks", "temp_bytes")


def figures(now: dict, before: dict | None, seconds: float) -> list[dict]:
    """The gauges as they are, and each counter as a rate against the sample before."""
    out = [{"name": "postgres.connections", "value": float(now["numbackends"])}, {"name": "postgres.size_bytes", "value": float(now["size"])}]
    if before and seconds > 0:
        for key in COUNTERS:
            out.append({"name": f"postgres.{key}_per_s", "value": max(0.0, (now[key] - before[key]) / seconds)})
        reads, hits = now["blks_read"] - before["blks_read"], now["blks_hit"] - before["blks_hit"]
        if reads + hits > 0:
            out.append({"name": "postgres.cache_hit_percent", "value": hits * 100.0 / (reads + hits)})
    return out


async def run(pool: asyncpg.Pool) -> None:
    before: dict | None = None
    at = 0.0
    while True:
        try:
            row = await pool.fetchrow(SQL)
            now, clock = dict(row), time.monotonic()
            await ingest.metrics(pool, "postgres", figures(now, before, clock - at))
            before, at = now, clock
        except Exception:  # noqa: BLE001 - try again next round
            logger.exception("sampling the database failed")
        await asyncio.sleep(EVERY)
