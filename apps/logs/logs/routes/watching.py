"""``/v1`` for what runs on its own: detections and alert rules."""

from __future__ import annotations

import datetime as dt
import json
import secrets

from sillo import HttpContext
from sillo.exceptions import HTTPException

from logs.routes.params import bad, body, integer, number, window
from logs.routes.reading import router, who
from logs.watch import alerts, outbox

MOST_RULES = 100


@router.get("/detections")
async def detections(ctx: HttpContext):
    core = who(ctx)
    await core.plan.need(core.pool, "unusual")
    rows = await core.pool.fetch("SELECT id, kind, subject, severity, title, detail, opened_at, last_seen, closed_at, muted_until FROM detections WHERE (closed_at IS NULL OR closed_at >= $1) ORDER BY closed_at IS NOT NULL, opened_at DESC LIMIT 200", window(ctx)[0])
    return {"data": [{**dict(r), "detail": json.loads(r["detail"])} for r in rows]}


@router.post("/detections/{item:int}/mute")
async def detection_mute(ctx: HttpContext, item: int):
    core = who(ctx)
    hours = number(await body(ctx), "hours", 24, 0, 24 * 90)
    if not await core.pool.fetchval("UPDATE detections SET muted_until = $2 WHERE id = $1 RETURNING id", item, dt.datetime.now(dt.UTC) + dt.timedelta(hours=hours)):
        raise HTTPException(status_code=404, detail="That detection is not here any more")
    return {"ok": True}


@router.get("/alerts")
async def alert_list(ctx: HttpContext):
    core = who(ctx)
    rules = await core.pool.fetch("SELECT id, name, metric, op, threshold, window_s, service, route, channel, webhook, cooldown_s, enabled, state, last_value, last_fired FROM alert_rules ORDER BY id")
    events = await core.pool.fetch("""SELECT e.rule_id, e.name, e.metric, e.state, e.value, e.threshold, e.detail, e.at, e.delivered, d.attempts, d.error, d.failed_at FROM alert_events e
        LEFT JOIN deliveries d ON d.event_id = e.id ORDER BY e.at DESC LIMIT $1""", integer(ctx, "limit", 50, 1, 200))  # fmt: skip
    return {"rules": [dict(r) for r in rules], "events": [dict(e) for e in events], "metrics": list(alerts.METRICS), "notices": list(alerts.NOTICES), "channels": list(alerts.CHANNELS)}


@router.post("/alerts")
async def alert_create(ctx: HttpContext):
    core = who(ctx)
    await core.plan.need(core.pool, "alerts")
    most = await core.plan.number(core.pool, "max_alerts") or MOST_RULES
    data = await body(ctx)
    metric, op, channel, url = data.get("metric"), data.get("op", ">"), data.get("channel") or "webhook", data.get("webhook") or None
    measured = metric in alerts.METRICS
    if not str(data.get("name") or "").strip():
        raise bad("An alert needs a name")
    if not measured and metric not in (*alerts.NOTICES, "any"):
        raise bad("There is nothing called that to watch")
    if op not in alerts.OPS or channel not in alerts.CHANNELS:
        raise bad("Unknown comparison or channel")
    if url:
        try:
            await outbox.public_address(str(url), core.settings.private_webhooks)
        except outbox.Refused as exc:
            raise bad(str(exc)) from exc
    if await core.pool.fetchval("SELECT count(*) FROM alert_rules") >= most:
        raise bad(f"This project can have {most} alert{'s' if most != 1 else ''}")
    secret = secrets.token_hex(24) if url and channel == "webhook" else None
    rule = await core.pool.fetchval("INSERT INTO alert_rules (name, metric, op, threshold, window_s, service, route, channel, webhook, secret, cooldown_s) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11) RETURNING id",
                                    str(data["name"]).strip()[:80], metric, op, float(number(data, "threshold")) if measured else 0.0, int(number(data, "window_s", 300, 60, 86_400)), data.get("service") or None,
                                    data.get("route") or None, channel, url, secret, int(number(data, "cooldown_s", 900, 0, 86_400)))  # fmt: skip
    return {"id": rule, "secret": secret}  # shown this once: it is how the receiver checks a message is ours


@router.patch("/alerts/{rule:int}")
async def alert_update(ctx: HttpContext, rule: int):
    core = who(ctx)
    data = await body(ctx)
    if "enabled" in data and not isinstance(data["enabled"], bool):
        raise bad("enabled must be true or false")
    threshold = float(number(data, "threshold")) if "threshold" in data else None
    if not await core.pool.fetchval("UPDATE alert_rules SET enabled = coalesce($2, enabled), threshold = coalesce($3, threshold), state = CASE WHEN $2 IS FALSE THEN 'ok' ELSE state END WHERE id = $1 RETURNING id", rule, data.get("enabled"), threshold):
        raise HTTPException(status_code=404, detail="That alert is not here any more")
    return {"ok": True}


@router.post("/alerts/{rule:int}/test")
async def alert_test(ctx: HttpContext, rule: int):
    """Send one message now, so a person can see it arrive."""
    core = who(ctx)
    async with core.pool.acquire() as conn, conn.transaction():
        row = await conn.fetchrow("SELECT * FROM alert_rules WHERE id = $1", rule)
        if row is None:
            raise HTTPException(status_code=404, detail="That alert is not here any more")
        if not row["webhook"]:
            raise bad("This alert has no address to send to")
        await alerts.fire(conn, row, "firing", "This is a test", None, dt.datetime.now(dt.UTC))
    return {"ok": True}


@router.delete("/alerts/{rule:int}")
async def alert_delete(ctx: HttpContext, rule: int):
    core = who(ctx)
    await core.pool.execute("DELETE FROM alert_rules WHERE id = $1", rule)
    return {"ok": True}
