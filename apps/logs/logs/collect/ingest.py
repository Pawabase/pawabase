"""What services send: log lines, the trace of each request, and measurements."""

from __future__ import annotations

import datetime as dt
import json
import math
from typing import Any

import asyncpg

from logs.collect import errors
from logs.collect.describe import clean
from logs.collect.live import Hub

MOST = 5_000


def when(value: Any, now: dt.datetime) -> dt.datetime:
    """The sender's time when it is believable. One wrong clock must not scatter rows across the years."""
    try:
        ts = dt.datetime.fromisoformat(value)
        ts = ts if ts.tzinfo else ts.replace(tzinfo=dt.UTC)
    except (TypeError, ValueError):
        return now
    return ts if now - dt.timedelta(hours=24) <= ts <= now + dt.timedelta(minutes=5) else now


def _json(value: Any) -> str | None:
    """JSON that Postgres stores: it refuses an escaped NUL in jsonb, and NaN is not JSON."""
    if value is None:
        return None
    try:
        return json.dumps(value, default=str, allow_nan=False).replace("\\u0000", "")
    except ValueError:
        return json.dumps(str(value))


def items(body: Any, key: str) -> list[dict[str, Any]]:
    found = body.get(key) if isinstance(body, dict) else None
    return [item for item in found[:MOST] if isinstance(item, dict)] if isinstance(found, list) else []


async def logs(pool: asyncpg.Pool, hub: Hub, source: str, events: list[dict[str, Any]]) -> int:
    now = dt.datetime.now(dt.UTC)
    rows = [(when(e.get("ts"), now), source, (clean(str(e.get("level") or "info"), 10) or "info").lower(), clean(str(e.get("message") or ""), 8000) or "",
             clean(str(e["request_id"]), 128) if e.get("request_id") else None, _json(e.get("fields")),
             clean(str(e["user_id"]), 128) if e.get("user_id") else None, clean(str(e["role"]), 60) if e.get("role") else None, clean(str(e["action"]), 120) if e.get("action") else None) for e in events]  # fmt: skip
    if not rows:
        return 0
    async with pool.acquire() as conn, conn.transaction():
        await conn.copy_records_to_table("logs", records=rows, columns=("ts", "source", "level", "message", "request_id", "fields", "user_id", "role", "action"))
        await errors.record(conn, [f for f in (errors.from_log(source, r[0], r[2], r[3], r[4]) for r in rows) if f])
    if hub.wanted():
        for r in rows:
            hub.publish({"type": "log", "ts": r[0].isoformat(), "source": r[1], "level": r[2], "message": r[3], "request_id": r[4], "user_id": r[6], "role": r[7], "action": r[8]})
    return len(rows)


async def traces(pool: asyncpg.Pool, source: str, found: list[dict[str, Any]]) -> int:
    now = dt.datetime.now(dt.UTC)
    rows, who = [], []
    for t in found:
        if not t.get("request_id"):
            continue
        status, took = t.get("status"), t.get("duration_ms")
        rows.append((when(t.get("started_at"), now), clean(str(t["request_id"]), 128), source, status if isinstance(status, int) and 0 <= status < 1000 else None,
                     float(took) if isinstance(took, (int, float)) and math.isfinite(took) else None, _json(t)))  # fmt: skip
        if t.get("user"):
            who.append((rows[-1][1], str(t["user"])))
    if rows:
        async with pool.acquire() as conn, conn.transaction():
            await conn.copy_records_to_table("traces", records=rows, columns=("ts", "request_id", "service", "status", "duration_ms", "data"))
            # the edge does not know who a request was from; the service that answered it does
            if who:
                await conn.executemany("UPDATE requests SET user_id = $2 WHERE request_id = $1 AND user_id IS NULL", who)
    return len(rows)


async def metrics(pool: asyncpg.Pool, source: str, found: list[dict[str, Any]]) -> int:
    now = dt.datetime.now(dt.UTC)
    rows = []
    for m in found:
        value = m.get("value")
        if m.get("name") and isinstance(value, (int, float)) and math.isfinite(value):
            rows.append((when(m.get("ts"), now), source, clean(str(m["name"]), 120), float(value), _json(m.get("tags"))))
    if rows:
        async with pool.acquire() as conn, conn.transaction():
            await conn.copy_records_to_table("metrics", records=rows, columns=("ts", "source", "name", "value", "tags"))
    return len(rows)
