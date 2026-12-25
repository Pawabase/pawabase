"""Observability: what each service costs to run, and the database statements that took longest."""

from __future__ import annotations

import asyncio
import datetime as dt
import statistics
from typing import Any

import asyncpg

from logs.read.stats import said, slot

#: The process numbers every service sends (see gatekit ``Shipper.sample``), in the order Compute shows them.
COMPUTE = ("cpu_percent", "memory_mb", "memory_limit_mb", "threads", "tasks", "open_files", "loop_lag_ms")


def step_for(minutes: int) -> int:
    return 60 if minutes <= 180 else 300 if minutes <= 1440 else 3600


async def compute(pool: asyncpg.Pool, minutes: int) -> dict[str, Any]:
    """Per service: the latest process numbers, how they moved over the window, and whether it has been reporting."""
    now = dt.datetime.now(dt.UTC)
    since, step = now - dt.timedelta(minutes=minutes), step_for(minutes)
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"SELECT source, name, {slot("ts", step)} AS t, avg(value) AS avg, max(value) AS max FROM metrics "
            "WHERE ts >= $1 AND name = ANY($2::text[]) GROUP BY 1, 2, 3 ORDER BY 3", since, [*COMPUTE, "memory_container_mb", "up"])
        seen = await conn.fetch("SELECT source, max(ts) AS last FROM metrics WHERE name = 'up' AND ts >= $1 GROUP BY 1", now - dt.timedelta(days=1))
    services: dict[str, dict[str, Any]] = {}
    for r in rows:
        one = services.setdefault(r["source"], {"service": r["source"], "series": {}})
        one["series"].setdefault(r["name"], []).append({"t": said(r["t"]), "avg": r["avg"], "max": r["max"]})
    last = {r["source"]: r["last"] for r in seen}
    out = []
    for name, one in sorted(services.items()):
        latest = {k: v[-1]["avg"] for k, v in one["series"].items() if v}
        peaks = {k: max(p["max"] for p in v) for k, v in one["series"].items() if v}
        age = (now - last[name]).total_seconds() if name in last else None
        # memory_container_mb is what the whole container holds; it is the number to compare with the limit
        out.append({"service": name, "latest": latest, "peak": peaks, "series": one["series"], "seconds_since_seen": age, "reporting": age is not None and age < 150})
    return {"window_minutes": minutes, "step_seconds": step, "services": out}


async def slow_queries(pool: asyncpg.Pool, minutes: int, over_ms: float, limit: int, service: str | None = None) -> dict[str, Any]:
    """The slow and failed database statements grouped by their text, slowest first, and how many ran in all (services count those, see gatekit ``Shipper``)."""
    since = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=minutes)
    at = slot("ts", step_for(minutes))

    async def read(sql: str, *args: Any) -> Any:
        async with pool.acquire() as conn:
            return await conn.fetch(sql, *args)

    # three independent reads, each on its own connection, at once
    rows, ran, spread = await asyncio.gather(
        read(
            "SELECT message AS sql, fields->>'service' AS service, count(*) AS calls, avg((fields->>'duration_ms')::float) AS avg_ms, max((fields->>'duration_ms')::float) AS max_ms, "
            "percentile_cont(0.95) WITHIN GROUP (ORDER BY (fields->>'duration_ms')::float) AS p95_ms, sum((fields->>'duration_ms')::float) AS total_ms, "
            "avg((fields->>'rows')::float) AS rows, count(*) FILTER (WHERE level = 'error') AS failed, max(ts) AS last, (array_agg(request_id ORDER BY (fields->>'duration_ms')::float DESC))[1] AS slowest_request "
            "FROM logs WHERE action = 'db.query' AND ts >= $1 AND fields->>'duration_ms' IS NOT NULL AND ($3::text IS NULL OR fields->>'service' = $3) "
            "GROUP BY 1, 2 HAVING max((fields->>'duration_ms')::float) >= $2 ORDER BY max_ms DESC LIMIT $4", since, over_ms, service, limit),
        read(f"SELECT {at} AS t, name, sum(value) AS n FROM metrics WHERE ts >= $1 AND name = ANY($2::text[]) GROUP BY 1, 2", since, ["db_queries", "db_query_ms"]),
        read(f"SELECT {at} AS t, count(*) AS slow FROM logs WHERE action = 'db.query' AND ts >= $1 AND (fields->>'duration_ms')::float >= $2 GROUP BY 1", since, over_ms),
    )
    spans = {t: {"calls": 0, "slow": 0, "ms": 0.0} for t in sorted({r["t"] for r in (*ran, *spread)})}
    for r in ran:
        spans[r["t"]]["calls" if r["name"] == "db_queries" else "ms"] = r["n"]
    for r in spread:
        spans[r["t"]]["slow"] = r["slow"]
    calls = sum(s["calls"] for s in spans.values())
    return {"window_minutes": minutes, "over_ms": over_ms, "total_queries": int(calls), "avg_ms": sum(s["ms"] for s in spans.values()) / calls if calls else 0.0,
            "data": [{**dict(r), "last": r["last"].isoformat()} for r in rows],
            "series": [{"t": said(t), "calls": int(s["calls"]), "slow": s["slow"], "avg_ms": s["ms"] / s["calls"] if s["calls"] else 0.0} for t, s in spans.items()]}  # fmt: skip


async def series(pool: asyncpg.Pool, name: str, source: str | None, minutes: int) -> dict[str, Any]:
    """One metric over time, for a custom dashboard panel; ``source`` narrows it to one service."""
    since, step = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=minutes), step_for(minutes)
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"SELECT source, {slot("ts", step)} AS t, avg(value) AS avg, max(value) AS max, sum(value) AS sum FROM metrics WHERE name = $1 AND ts >= $2 "
            "AND ($3::text IS NULL OR source = $3) GROUP BY 1, 2 ORDER BY 2", name, since, source)
    lines: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        lines.setdefault(r["source"], []).append({"t": said(r["t"]), "avg": r["avg"], "max": r["max"], "sum": r["sum"]})
    return {"name": name, "step_seconds": step, "lines": [{"source": k, "points": v, "mean": statistics.fmean(p["avg"] for p in v)} for k, v in sorted(lines.items())]}


async def catalogue(pool: asyncpg.Pool) -> list[dict[str, Any]]:
    """Every metric name that has been sent in the last day, with who sends it."""
    since = dt.datetime.now(dt.UTC) - dt.timedelta(days=1)
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT name, array_agg(DISTINCT source ORDER BY source) AS sources FROM metrics WHERE ts >= $1 GROUP BY 1 ORDER BY 1", since)
    return [{"name": r["name"], "sources": r["sources"]} for r in rows]
