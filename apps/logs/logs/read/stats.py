"""Numbers from the rollups: exact however much was thinned out of the request table."""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from typing import Any

import asyncpg

from logs.store.schema import BOUNDS_US, BUCKETS, DIMENSIONS

SUMS = "sum(n)::bigint AS n, sum(dur_us)::bigint AS dur_us, sum(bytes_in)::bigint AS bytes_in, sum(bytes_out)::bigint AS bytes_out, ARRAY[" + ", ".join(f"sum(lat[{i}])::bigint" for i in range(1, BUCKETS + 1)) + "] AS lat"


def slot(column: str, seconds: int) -> str:
    """SQL for the start of the stretch *column* falls in, in seconds since 1970."""
    return f"(floor(extract(epoch FROM {column}) / {seconds}) * {seconds})::bigint"


def said(seconds: int) -> str:
    return dt.datetime.fromtimestamp(seconds, dt.UTC).isoformat()


def percentile(hist: list[int], q: float) -> float:
    """The *q* quantile (0..1) of a latency histogram, in milliseconds, interpolated inside its bucket."""
    total = sum(hist)
    if not total:
        return 0.0
    target, seen, low = q * total, 0, 0
    for i, count in enumerate(hist):
        high = BOUNDS_US[i] if i < len(BOUNDS_US) else BOUNDS_US[-1] * 2
        if count and seen + count >= target:
            return (low + (high - low) * ((target - seen) / count)) / 1000
        seen, low = seen + count, high
    return BOUNDS_US[-1] / 1000


def summary(rows: Iterable[asyncpg.Record]) -> dict[str, Any]:
    n = e5 = e4 = dur = b_in = b_out = 0
    hist = [0] * BUCKETS
    for r in rows:
        n += r["n"]
        if "cls" in r.keys():  # noqa: SIM118 - a Record iterates its values
            e5 += r["n"] if r["cls"] == 5 else 0
            e4 += r["n"] if r["cls"] == 4 else 0
        else:
            e5 += r["e5"]
            e4 += r["e4"]
        dur += r["dur_us"]
        b_in += r["bytes_in"]
        b_out += r["bytes_out"]
        for i, value in enumerate(r["lat"]):
            hist[i] += value
    timed = sum(hist)  # websockets are counted but not timed
    return {"requests": n, "server_errors": e5, "client_errors": e4, "error_rate": (e5 / n) if n else 0.0, "avg_ms": (dur / timed / 1000) if timed else 0.0,
            "p50_ms": percentile(hist, 0.5), "p95_ms": percentile(hist, 0.95), "p99_ms": percentile(hist, 0.99), "bytes_in": b_in, "bytes_out": b_out}  # fmt: skip


def plan(minutes: int) -> tuple[str, int]:
    """Which rollup answers a window, and how many seconds one chart point covers."""
    if minutes <= 180:
        return "minute", 60
    if minutes <= 1440:
        return "minute", 300
    if minutes <= 10080:
        return "hour", 3600
    return "hour", 6 * 3600


def change(now: dict[str, Any], before: dict[str, Any]) -> dict[str, float | None]:
    """How far each number moved, as a fraction of what it was (``None`` when there was nothing before)."""
    return {k: ((now[k] - before[k]) / before[k] if before[k] else None) for k in now}


async def overview(pool: asyncpg.Pool, minutes: int, service: str | None = None, each: bool = False) -> dict[str, Any]:
    """Totals and a chart for the window. ``each`` gives every service its own chart too, so a page about all of them is one question."""
    unit, step = plan(minutes)
    now = dt.datetime.now(dt.UTC)
    since, before = now - dt.timedelta(minutes=minutes), now - dt.timedelta(minutes=2 * minutes)
    if unit == "hour":
        since, before = (t.replace(minute=0, second=0, microsecond=0) for t in (since, before))
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"SELECT {slot("bucket", step)} AS t, service, cls, {SUMS} FROM rollup_{unit} WHERE bucket >= $1 AND ($2::text IS NULL OR service = $2) GROUP BY 1, 2, 3", since, service)
        previous = await conn.fetch(f"SELECT cls, {SUMS} FROM rollup_{unit} WHERE bucket >= $1 AND bucket < $2 AND ($3::text IS NULL OR service = $3) GROUP BY 1", before, since, service)
        noticed = await conn.fetch("SELECT id, kind, title, severity, opened_at, closed_at FROM detections WHERE (closed_at IS NULL OR closed_at >= $1) ORDER BY opened_at DESC LIMIT 20", since)
    points: dict[int, list[asyncpg.Record]] = {}
    services: dict[str, list[asyncpg.Record]] = {}
    classes: dict[int, int] = {}
    for r in rows:
        points.setdefault(r["t"], []).append(r)
        services.setdefault(r["service"], []).append(r)
        classes[r["cls"]] = classes.get(r["cls"], 0) + r["n"]
    totals, was = summary(rows), summary(previous)
    start = int(since.timestamp()) // step * step
    stamps = range(start, int(now.timestamp()) + 1, step)
    by_service = [{"service": k, **summary(v)} for k, v in sorted(services.items(), key=lambda kv: -sum(r["n"] for r in kv[1]))]
    if each:
        for entry in by_service:
            mine: dict[int, list[asyncpg.Record]] = {}
            for r in services[entry["service"]]:
                mine.setdefault(r["t"], []).append(r)
            entry["series"] = [{"t": said(t), **summary(mine.get(t, []))} for t in stamps]
    return {"window_minutes": minutes, "step_seconds": step, "totals": totals, "previous": was, "change": change(totals, was),
            "series": [{"t": said(t), **summary(points.get(t, []))} for t in stamps],  # a quiet stretch is a zero, not a gap closed up
            "by_service": by_service,
            "by_status": {f"{k}xx": v for k, v in sorted(classes.items())}, "detections": [dict(r) for r in noticed]}  # fmt: skip


ORDERS = {"requests": "n", "errors": "e5", "client_errors": "e4", "bandwidth": "bytes_out", "slowest": "1.0 * dur_us / greatest(n, 1)", "time": "dur_us"}


#: A route's name starts with the service that answers it: ``tablo GET /rest/v1/orders``.
OF_SERVICE = "substr(name, 1, length($3::text)) = $3::text"


def of(service: str | None) -> str:
    return f"{service} " if service else ""


async def breakdown(pool: asyncpg.Pool, minutes: int, by: str, order: str = "requests", limit: int = 25, service: str | None = None) -> list[dict[str, Any]]:
    """Traffic grouped by one dimension. ``time`` orders by total time spent, which is where making something faster pays most. ``service`` keeps one
    service's routes, and their shares are then of that service's requests."""
    if by not in DIMENSIONS:
        raise ValueError(f"by must be one of {', '.join(DIMENSIONS)}")
    if order not in ORDERS:
        raise ValueError(f"order must be one of {', '.join(ORDERS)}")
    since = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=minutes + 5)
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"SELECT * FROM (SELECT name, sum(e4)::bigint AS e4, sum(e5)::bigint AS e5, {SUMS} FROM rollup_dim WHERE dim = $1 AND bucket >= $2 AND {OF_SERVICE} GROUP BY 1) t ORDER BY {ORDERS[order]} DESC, name LIMIT {int(limit)}", by, since, of(service))
        total = await conn.fetchval(f"SELECT sum(n) FROM rollup_dim WHERE dim = $1 AND bucket >= $2 AND {OF_SERVICE}", by, since, of(service)) or 0
    out = []
    for r in rows:
        s = summary([r])
        out.append({"name": r["name"], "n": s["requests"], "errors": s["server_errors"], "share": s["requests"] / total if total else 0.0, **{k: s[k] for k in ("client_errors", "error_rate", "avg_ms", "p50_ms", "p95_ms", "p99_ms", "bytes_in", "bytes_out")}})
    return out


async def routes_over_time(pool: asyncpg.Pool, minutes: int, service: str, limit: int = 200) -> dict[str, Any]:
    """Each of a service's busiest routes in equal stretches of the window: requests, failures and bytes. What a service was asked to do, when."""
    step = 300 if minutes <= 180 else 1800 if minutes <= 1440 else 6 * 3600 if minutes <= 10080 else 12 * 3600
    now = dt.datetime.now(dt.UTC)
    first = int((now - dt.timedelta(minutes=minutes)).timestamp()) // step * step
    stamps = {t: i for i, t in enumerate(range(first, int(now.timestamp()) + 1, step))}
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            f"SELECT name, {slot("bucket", step)} AS t, sum(n)::bigint AS n, sum(e4)::bigint AS e4, sum(e5)::bigint AS e5, sum(bytes_in)::bigint AS bytes_in, sum(bytes_out)::bigint AS bytes_out "
            f"FROM rollup_dim WHERE dim = $1 AND bucket >= $2 AND {OF_SERVICE} GROUP BY 1, 2", "route", dt.datetime.fromtimestamp(first, dt.UTC), of(service))  # fmt: skip
    routes: dict[str, dict[str, Any]] = {}
    for r in rows:
        at = stamps.get(r["t"])
        if at is None:
            continue
        route = routes.setdefault(r["name"], {"name": r["name"], **{k: [0] * len(stamps) for k in ("n", "refused", "failed", "bytes_in", "bytes_out")}})
        for key, column in (("n", "n"), ("refused", "e4"), ("failed", "e5"), ("bytes_in", "bytes_in"), ("bytes_out", "bytes_out")):
            route[key][at] = r[column]
    ranked = sorted(routes.values(), key=lambda route: (-sum(route["n"]), route["name"]))
    return {"window_minutes": minutes, "step_seconds": step, "times": [said(t) for t in stamps], "routes": ranked[:limit]}


async def one(pool: asyncpg.Pool, minutes: int, by: str, name: str) -> dict[str, Any]:
    """One route (or address, key, country ...) over time."""
    if by not in DIMENSIONS:
        raise ValueError(f"by must be one of {', '.join(DIMENSIONS)}")
    step = 300 if minutes <= 1440 else 3600 if minutes <= 10080 else 6 * 3600
    since = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=minutes + 5)
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"SELECT {slot("bucket", step)} AS t, sum(e4)::bigint AS e4, sum(e5)::bigint AS e5, {SUMS} FROM rollup_dim WHERE dim = $1 AND name = $2 AND bucket >= $3 GROUP BY 1 ORDER BY 1", by, name, since)
    return {"name": name, "totals": summary(rows), "series": [{"t": said(r["t"]), **summary([r])} for r in rows]}


async def usage(pool: asyncpg.Pool, days: int) -> list[dict[str, Any]]:
    since = (dt.datetime.now(dt.UTC) - dt.timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"SELECT {slot("bucket", 86400)} AS t, sum(n)::bigint AS requests, coalesce(sum(n) FILTER (WHERE cls = 5), 0)::bigint AS errors, sum(bytes_in)::bigint AS bytes_in, sum(bytes_out)::bigint AS bytes_out FROM rollup_hour WHERE bucket >= $1 GROUP BY 1 ORDER BY 1", since)
    return [{"day": said(r["t"])[:10], **{k: r[k] for k in ("requests", "errors", "bytes_in", "bytes_out")}} for r in rows]
