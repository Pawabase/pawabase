"""Noticing things nobody wrote a rule for. Each round compares the last five minutes with this project's own normal day, looks at who is
calling and whether its services still report in, and opens or closes a detection.

"Normal" is the median of the five-minute windows over the last day, and how far they usually stray from it (the median absolute
deviation), so one bad hour does not become the new normal and a naturally spiky project is not reported every time it spikes.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import statistics
from typing import Any

import asyncpg

from logs.read.stats import SUMS, summary
from logs.watch import alerts
from logs.watch.finding import Finding

logger = logging.getLogger("logs.detect")
#: Five-minute windows of history (two hours) needed before "unusual" means anything, and how unusual is worth saying.
ENOUGH = 24
UNUSUAL = 6.0
#: A detection closes after this long without being seen again.
QUIET = dt.timedelta(minutes=10)


def strangeness(value: float, history: list[float], floor: float) -> tuple[float, float]:
    """``(how many usual deviations above normal, normal)``. *floor* is the least that counts as a deviation, for numbers that hardly move."""
    normal = statistics.median(history)
    spread = 1.4826 * statistics.median(abs(x - normal) for x in history)
    return (value - normal) / max(spread, floor, normal * 0.1), normal


def unusual(now: dict[str, Any], history: list[dict[str, Any]]) -> list[Finding]:
    """What is out of the ordinary about the last five minutes (*now*) given the windows before it."""
    if len(history) < ENOUGH:
        return []
    found = []
    score, normal = strangeness(now["requests"], [h["requests"] for h in history], 20)
    if score > UNUSUAL and now["requests"] > 3 * normal:
        found.append(Finding("traffic_spike", "warning", f"Traffic is {now['requests'] / max(normal, 1):.0f}x normal", detail={"requests": now["requests"], "normal": normal}))
    elif normal >= 50 and now["requests"] < normal * 0.1 and min(h["requests"] for h in history) > normal * 0.2:
        found.append(Finding("traffic_drop", "critical", "Traffic has almost stopped", detail={"requests": now["requests"], "normal": normal}))
    busy = [h for h in history if h["requests"] >= 10]
    if now["requests"] >= 20 and len(busy) >= ENOUGH:
        score, normal = strangeness(now["error_rate"], [h["error_rate"] for h in busy], 0.005)
        if score > UNUSUAL and now["error_rate"] >= 0.02:
            found.append(Finding("error_spike", "critical", f"{now['error_rate']:.0%} of requests are failing", detail={"error_rate": now["error_rate"], "normal": normal}))
        score, normal = strangeness(now["p95_ms"], [h["p95_ms"] for h in busy], 50)
        if score > UNUSUAL and now["p95_ms"] > 2 * normal:
            found.append(Finding("slow", "warning", f"Requests are much slower than usual: p95 is {now['p95_ms']:.0f} ms, normally {normal:.0f} ms", detail={"p95_ms": now["p95_ms"], "normal": normal}))
    score, normal = strangeness(now["bytes_out"], [h["bytes_out"] for h in history], 50_000_000)
    if score > UNUSUAL and now["bytes_out"] > 3 * normal:
        found.append(Finding("bandwidth_spike", "warning", f"{now['bytes_out'] / 1e6:.0f} MB sent in five minutes, normally {normal / 1e6:.0f} MB", detail={"bytes_out": now["bytes_out"], "normal": normal}))
    return found


async def traffic(conn: asyncpg.Connection, now: dt.datetime) -> list[Finding]:
    end = now.replace(second=0, microsecond=0)
    epoch = int(end.timestamp())
    rows = await conn.fetch(f"SELECT floor(({epoch} - 1 - extract(epoch FROM bucket)) / 300)::int AS ago, cls, {SUMS} FROM rollup_minute WHERE bucket >= $1 AND bucket < $2 GROUP BY 1, 2", end - dt.timedelta(days=1), end)
    by: dict[int, list[asyncpg.Record]] = {}
    for r in rows:
        by.setdefault(r["ago"], []).append(r)
    if not by:
        return []
    # windows with no traffic at all count as zero, from the first one that had any
    return unusual(summary(by.get(0, [])), [summary(by.get(i, [])) for i in range(1, max(by) + 1)])


async def callers(conn: asyncpg.Connection, now: dt.datetime) -> list[Finding]:
    """Addresses that behave like an attack, and secret keys used from places one server cannot be in."""
    out: list[Finding] = []
    since = now - dt.timedelta(minutes=5)
    for r in await conn.fetch("""SELECT ip, count(*) FILTER (WHERE status IN (401, 403)) AS refused, count(*) FILTER (WHERE status = 404) AS missing,
            count(DISTINCT path) FILTER (WHERE status = 404) AS paths FROM requests WHERE ts >= $1 AND status IN (401, 403, 404) AND ip IS NOT NULL GROUP BY 1 HAVING count(*) >= 50""", since):  # fmt: skip
        if r["refused"] >= 50:
            out.append(Finding("credential_guessing", "critical", f"{r['ip']} was refused {r['refused']} times in five minutes", r["ip"], {"ip": r["ip"], "refused": r["refused"]}))
        if r["paths"] >= 30:
            out.append(Finding("scanning", "warning", f"{r['ip']} tried {r['paths']} addresses that do not exist", r["ip"], {"ip": r["ip"], "paths": r["paths"]}))
    for r in await conn.fetch("""SELECT name, n, total FROM (SELECT name, sum(n) AS n, sum(sum(n)) OVER () AS total, count(*) OVER () AS clients
            FROM rollup_dim WHERE dim = 'ip' AND bucket >= $1 AND name <> '(other)' GROUP BY 1) t WHERE clients > 1 AND n >= 3000 AND n > total * 0.6""", since):  # fmt: skip
        out.append(Finding("flood", "warning", f"{r['name']} sends {r['n'] / r['total']:.0%} of all requests", r["name"], {"ip": r["name"], "requests": int(r["n"])}))
    for r in await conn.fetch("SELECT key_id, array_agg(DISTINCT country) AS countries FROM requests WHERE ts >= $1 AND role = 'service_role' AND country IS NOT NULL AND country NOT IN ('XX', 'T1') GROUP BY 1 HAVING count(DISTINCT country) >= 3", now - dt.timedelta(hours=1)):
        out.append(Finding("secret_key_spread", "critical", f"A secret key was used from {len(r['countries'])} countries in an hour", r["key_id"] or "", {"key": r["key_id"], "countries": r["countries"]}))
    return out


async def heartbeats(conn: asyncpg.Connection, now: dt.datetime) -> list[Finding]:
    """Services report ``up`` every half minute. One that stopped while others continue is down; all of them stopping is one thing, not seven."""
    seen = {r["source"]: r["at"] for r in await conn.fetch("SELECT source, max(ts) AS at FROM metrics WHERE name = 'up' AND ts >= $1 GROUP BY 1", now - dt.timedelta(hours=6))}
    silent = {s: at for s, at in seen.items() if now - at > dt.timedelta(minutes=2)}
    if silent and len(silent) == len(seen):
        return [Finding("offline", "critical", "None of this project's services are reporting", detail={"since": max(seen.values()).isoformat()})]
    return [Finding("service_down", "critical", f"{s} stopped reporting", s, {"service": s, "since": at.isoformat()}) for s, at in silent.items()]


async def settle(conn: asyncpg.Connection, found: list[Finding], now: dt.datetime) -> tuple[int, int]:
    """Open what is new, keep what continues, close what has gone quiet. Anything opened or closed goes to the alert rules that asked for it."""
    opened = closed = 0
    for f in found:
        row = await conn.fetchrow("""INSERT INTO detections AS d (kind, subject, severity, title, detail, opened_at, last_seen) VALUES ($1, $2, $3, $4, $5, $6, $6)
            ON CONFLICT (kind, subject) WHERE closed_at IS NULL DO UPDATE SET last_seen = $6, title = EXCLUDED.title, detail = EXCLUDED.detail, severity = EXCLUDED.severity RETURNING id, (opened_at = last_seen) AS new, muted_until""",
            f.kind, f.subject, f.severity, f.title, json.dumps(f.detail), now)  # fmt: skip
        if row["new"]:
            opened += 1
            again = await conn.fetchval("SELECT max(muted_until) AS muted_until FROM detections WHERE kind = $1 AND subject = $2", f.kind, f.subject)
            if not (again and again > now):
                await alerts.notice(conn, f.kind, f.title, "firing")
    for r in await conn.fetch("UPDATE detections SET closed_at = $1 WHERE closed_at IS NULL AND last_seen < $2 RETURNING kind, title, muted_until", now, now - QUIET):
        closed += 1
        if not (r["muted_until"] and r["muted_until"] > now):
            await alerts.notice(conn, r["kind"], r["title"], "ok")
    return opened, closed


async def announce_errors(conn: asyncpg.Connection, since: dt.datetime, now: dt.datetime) -> None:
    """One message per round and kind, however many errors appeared (a bad deploy makes dozens at once)."""
    fresh: dict[str, list[str]] = {}
    for r in await conn.fetch("SELECT title, (regressed_at IS NOT NULL AND regressed_at > $1) AS back FROM error_groups WHERE status = 'open' AND ((created_at > $1 AND created_at <= $2) OR (regressed_at > $1 AND regressed_at <= $2)) ORDER BY last_seen LIMIT 500", since, now):
        fresh.setdefault("error_returned" if r["back"] else "new_error", []).append(r["title"])
    for kind, titles in fresh.items():
        more = f" and {len(titles) - 3} more" if len(titles) > 3 else ""
        await alerts.notice(conn, kind, f"{'Came back' if kind == 'error_returned' else 'New error'}: {'; '.join(titles[:3])}{more}", "firing")


async def once(pool: asyncpg.Pool, since: dt.datetime | None = None, now: dt.datetime | None = None) -> tuple[int, int]:
    now = now or dt.datetime.now(dt.UTC)
    found: list[Finding] = []
    async with pool.acquire() as conn:
        for look in (traffic, callers, heartbeats):
            try:
                found.extend(await look(conn, now))
            except Exception:  # noqa: BLE001 - one check failing must not blind the others
                logger.exception("%s failed", look.__name__)
        async with conn.transaction():
            result = await settle(conn, found, now)
            if since is not None:
                await announce_errors(conn, since, now)
    return result


async def run(pool: asyncpg.Pool, interval: int) -> None:
    since = dt.datetime.now(dt.UTC)
    while True:
        await asyncio.sleep(interval)
        now = dt.datetime.now(dt.UTC)
        try:
            await once(pool, since, now)
            since = now
        except Exception:  # noqa: BLE001 - look again next round, from the same moment
            logger.exception("detection failed")
