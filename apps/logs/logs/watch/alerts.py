"""Alert rules. A rule is either a number crossing a line (error rate, p95, requests, bandwidth, for the whole project, one service or one route) or
something being noticed (a detection, a new error). It fires once, says when it is over, and stays quiet during its cooldown.

Firing writes the event and its message together; ``outbox`` sends it. So a receiver that is down delays an alert and never loses one."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from typing import Any

import asyncpg

from logs.read.stats import SUMS, summary
from logs.settings import load

logger = logging.getLogger("logs.alerts")
METRICS = ("error_rate", "p50_ms", "p95_ms", "p99_ms", "avg_ms", "requests", "server_errors", "client_errors", "bytes_out", "bytes_in")
#: What a rule can listen for instead of a number. ``any`` is every one of them.
NOTICES = ("new_error", "error_returned", "traffic_spike", "traffic_drop", "error_spike", "slow", "bandwidth_spike", "service_down", "offline",
           "credential_guessing", "scanning", "flood", "secret_key_spread")  # fmt: skip
OPS = {">": lambda a, b: a > b, "<": lambda a, b: a < b, ">=": lambda a, b: a >= b, "<=": lambda a, b: a <= b}
CHANNELS = ("webhook", "slack", "discord")


def message(channel: str, payload: dict[str, Any]) -> dict[str, Any]:
    if channel == "webhook":
        return payload
    icon = "\N{LARGE RED CIRCLE}" if payload["state"] == "firing" else "\N{LARGE GREEN CIRCLE}"
    text = f"{icon} {payload['alert']}: {payload['summary']} ({load().project})"
    return {"text": text} if channel == "slack" else {"content": text[:1900], "allowed_mentions": {"parse": []}}


async def fire(conn: asyncpg.Connection, rule: asyncpg.Record, state: str, summary_text: str, value: float | None, now: dt.datetime) -> None:
    event = await conn.fetchval("INSERT INTO alert_events (rule_id, name, metric, state, value, threshold, delivered, detail, at) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9) RETURNING id",
                                rule["id"], rule["name"], rule["metric"], state, value, rule["threshold"], not rule["webhook"], summary_text, now)  # fmt: skip
    if rule["webhook"]:
        payload = {"id": event, "alert": rule["name"], "project": load().project, "metric": rule["metric"], "state": state, "summary": summary_text, "value": value, "threshold": rule["threshold"],
                   "service": rule["service"], "route": rule["route"], "at": now.isoformat()}  # fmt: skip
        await conn.execute("INSERT INTO deliveries (event_id, url, secret, body) VALUES ($1, $2, $3, $4)", event, rule["webhook"], rule["secret"] if rule["channel"] == "webhook" else None, json.dumps(message(rule["channel"], payload)))


def cooling(rule: asyncpg.Record, now: dt.datetime) -> bool:
    return bool(rule["last_fired"] and (now - rule["last_fired"]).total_seconds() < rule["cooldown_s"])


async def notice(conn: asyncpg.Connection, kind: str, text: str, state: str) -> None:
    """Tell the rules that listen for *kind*. No cooldown: a detection or an error is already announced once, however often it is seen."""
    now = dt.datetime.now(dt.UTC)
    for rule in await conn.fetch("SELECT * FROM alert_rules WHERE enabled AND metric IN ($1, 'any') FOR UPDATE", kind):
        await fire(conn, rule, state, text, None, now)
        still = await conn.fetchval("SELECT EXISTS (SELECT 1 FROM detections WHERE closed_at IS NULL AND (kind = $1 OR $1 = 'any'))", rule["metric"])
        await conn.execute("UPDATE alert_rules SET state = $2, last_fired = CASE WHEN $3 THEN $4 ELSE last_fired END WHERE id = $1", rule["id"], "firing" if still else "ok", state == "firing", now)


async def value_of(conn: asyncpg.Connection, rule: asyncpg.Record, now: dt.datetime) -> float:
    since = now - dt.timedelta(seconds=rule["window_s"])
    if rule["route"]:  # routes are counted in five-minute buckets
        since = since.replace(minute=since.minute // 5 * 5, second=0, microsecond=0)
        rows = await conn.fetch(f"SELECT coalesce(sum(e4), 0)::bigint AS e4, coalesce(sum(e5), 0)::bigint AS e5, {SUMS} FROM rollup_dim WHERE dim = 'route' AND name = $1 AND bucket >= $2 HAVING sum(n) > 0", rule["route"], since)
    else:
        rows = await conn.fetch(f"SELECT cls, {SUMS} FROM rollup_minute WHERE bucket >= $1 AND ($2::text IS NULL OR service = $2) GROUP BY 1", since.replace(second=0, microsecond=0), rule["service"])
    return float(summary(rows)[rule["metric"]])


def say(rule: asyncpg.Record, value: float, state: str) -> str:
    what = rule["metric"].removesuffix("_ms").replace("_", " ")
    shown = f"{value:.2%}" if rule["metric"] == "error_rate" else f"{value:,.0f}{' ms' if rule['metric'].endswith('_ms') else ''}"
    where = f" on {rule['route'] or rule['service']}" if rule["route"] or rule["service"] else ""
    return f"{what}{where} is {shown}" + ("" if state == "firing" else ", back to normal")


async def check(pool: asyncpg.Pool) -> int:
    """Evaluate every enabled number rule once; returns how many changed state."""
    changed = 0
    async with pool.acquire() as conn:
        for rule in await conn.fetch("SELECT * FROM alert_rules WHERE enabled AND metric = ANY($1::text[]) ORDER BY id", list(METRICS)):
            try:
                now = dt.datetime.now(dt.UTC)
                value = await value_of(conn, rule, now)
                breached = OPS[rule["op"]](value, rule["threshold"])
                state = "firing" if breached and rule["state"] != "firing" and not cooling(rule, now) else "ok" if not breached and rule["state"] == "firing" else None
                async with conn.transaction():
                    await conn.execute("UPDATE alert_rules SET last_value = $2, state = coalesce($3, state), last_fired = CASE WHEN $3 = 'firing' THEN $4 ELSE last_fired END WHERE id = $1", rule["id"], value, state, now)
                    if state:
                        await fire(conn, rule, state, say(rule, value, state), value, now)
                        changed += 1
            except Exception:  # noqa: BLE001 - a bad rule never stops the others
                logger.exception("alert rule %s failed", rule["id"])
    return changed


async def run(pool: asyncpg.Pool, interval: int) -> None:
    while True:
        try:
            await check(pool)
        except Exception:  # noqa: BLE001
            logger.exception("alert check failed")
        await asyncio.sleep(interval)
