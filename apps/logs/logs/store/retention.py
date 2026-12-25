"""Retention: how many days of each kind are kept (``LOGS_*_DAYS``). Older rows are deleted in small batches, so a sweep never holds the tables for long."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from collections.abc import Awaitable, Callable

import asyncpg

from logs.settings import Settings
from logs.store import lite

logger = logging.getLogger("logs.retention")
BATCH = 20_000
BULKY = ("requests", "logs", "traces", "metrics")  # the row-by-row tables; the totals are small and stay


def rules(settings: Settings, kept: int = 0) -> tuple[tuple[str, str, int], ...]:
    """``(table, time column, days to keep)``. *kept*: the days the plan keeps requests and log lines, which counts before the setting."""
    requests_days, logs_days = kept or settings.requests_days, kept or settings.logs_days
    return (("requests", "ts", requests_days), ("logs", "ts", logs_days), ("traces", "ts", requests_days), ("metrics", "ts", logs_days),
            ("rollup_minute", "bucket", settings.minute_days), ("rollup_dim", "bucket", settings.minute_days), ("rollup_hour", "bucket", settings.hour_days),
            ("error_groups", "last_seen", settings.minute_days), ("detections", "closed_at", settings.minute_days), ("alert_events", "at", settings.minute_days), ("deliveries", "created_at", 14))  # fmt: skip


async def shrink(conn: lite.Connection, most_mb: int) -> int:
    """Delete the oldest rows until the file holds no more than *most_mb*."""
    removed = 0
    while await lite.used_mb(conn) > most_mb:
        gone = 0
        for table in BULKY:
            tenth = await conn.fetchval(f"SELECT count(*) / 10 + 1 FROM {table}")
            gone += int((await conn.execute(f"DELETE FROM {table} WHERE ctid IN (SELECT ctid FROM {table} ORDER BY ts LIMIT {tenth})")).split()[-1])
        if not gone:
            break
        removed += gone
    return removed


async def sweep(pool: asyncpg.Pool | lite.Pool, settings: Settings, kept: int = 0) -> int:
    removed = 0
    now = dt.datetime.now(dt.UTC)
    async with pool.acquire() as conn:
        for table, column, days in rules(settings, kept):
            cutoff = now - dt.timedelta(days=days)
            while True:
                done = await conn.execute(f"DELETE FROM {table} WHERE ctid IN (SELECT ctid FROM {table} WHERE {column} < $1 LIMIT {BATCH})", cutoff)
                count = int(done.split()[-1])
                removed += count
                if count < BATCH:
                    break
        if settings.max_mb and isinstance(conn, lite.Connection):
            removed += await shrink(conn, settings.max_mb)
    return removed


async def run(pool: asyncpg.Pool, settings: Settings, kept: Callable[[], Awaitable[int]]) -> None:
    while True:
        try:
            if removed := await sweep(pool, settings, await kept()):
                logger.info("retention: removed %s old rows", removed)
        except Exception:  # noqa: BLE001 - try again next round
            logger.exception("retention sweep failed")
        await asyncio.sleep(settings.retention_interval)
