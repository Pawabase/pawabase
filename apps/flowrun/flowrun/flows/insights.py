"""What Analytics shows about FLOWRUN: its runs, the events that came in and the webhooks that went out, all counted by the database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from gatekit.database import epoch
from tortoise import connections

#: (a window up to this many minutes, seconds one point of its chart covers)
STEPS = ((15, 60), (60, 120), (360, 600), (1440, 1800), (10080, 6 * 3600), (20160, 12 * 3600))
LISTED = 10
FLOWS = 200


def said(seconds: float) -> str:
    return datetime.fromtimestamp(int(seconds), UTC).isoformat()


async def read(minutes: int) -> dict[str, Any]:
    db = connections.get("default")
    step = next((step for upto, step in STEPS if minutes <= upto), 86400)
    now = datetime.now(UTC)
    since, before = now - timedelta(minutes=minutes), now - timedelta(minutes=2 * minutes)
    at = epoch(db, "created_at")
    slot = f"CAST(floor({at} / $1) * $1 AS BIGINT)"

    async def rows(sql: str, *values: Any) -> list[dict[str, Any]]:
        return [dict(row) for row in (await db.execute_query(sql, list(values)))[1]]

    first = int(since.timestamp()) // step * step

    def over_time(found: list[dict[str, Any]], *names: str) -> list[dict[str, Any]]:
        """One point per step, quiet ones too."""
        held = {row["t"]: row for row in found}
        return [{"t": said(t), **{name: held[t][name] if t in held else 0 for name in names}} for t in range(first, int(now.timestamp()) + 1, step)]

    runs = await rows(f"SELECT {slot} AS t, count(*) FILTER (WHERE status <> 'failed') AS succeeded, count(*) FILTER (WHERE status = 'failed') AS failed FROM pb_flow_runs WHERE created_at >= $2 GROUP BY 1", step, since)
    # the slowest 5% begin at the row 95% of the way down a flow's runs, fastest first: said this way it works on both databases
    flows = await rows(
        "SELECT flow, count(*) AS runs, count(*) FILTER (WHERE status = 'failed') AS failed, avg(duration_ms) AS avg_ms, min(CASE WHEN place >= 0.95 * held THEN duration_ms END) AS p95_ms, max(duration_ms) AS max_ms "
        "FROM (SELECT flow, status, duration_ms, row_number() OVER (PARTITION BY flow ORDER BY duration_ms) AS place, count(*) OVER (PARTITION BY flow) AS held FROM pb_flow_runs WHERE created_at >= $1) AS ranked "
        f"GROUP BY flow ORDER BY 2 DESC, flow LIMIT {FLOWS}", since)  # fmt: skip
    triggers = await rows('SELECT "trigger" AS name, count(*) AS runs, count(*) FILTER (WHERE status = \'failed\') AS failed FROM pb_flow_runs WHERE created_at >= $1 GROUP BY 1 ORDER BY 2 DESC, 1', since)
    failures = await rows(
        f"SELECT flow, substr(coalesce(error, ''), 1, 240) AS error, max(\"trigger\") AS \"trigger\", count(*) AS count, max({at}) AS last FROM pb_flow_runs "
        f"WHERE status = 'failed' AND created_at >= $1 GROUP BY 1, 2 ORDER BY 5 DESC LIMIT {LISTED}", since)  # fmt: skip
    [previous] = await rows("SELECT count(*) AS runs, count(*) FILTER (WHERE status = 'failed') AS failed FROM pb_flow_runs WHERE created_at >= $1 AND created_at < $2", before, since)

    events = await rows(f"SELECT {slot} AS t, count(*) AS events FROM pb_event_log WHERE created_at >= $2 GROUP BY 1", step, since)
    names = await rows(f"SELECT name, count(*) AS count FROM pb_event_log WHERE created_at >= $1 GROUP BY name ORDER BY 2 DESC, name LIMIT {LISTED}", since)
    calls = await rows(
        f"SELECT {slot} AS t, count(*) FILTER (WHERE status = 'delivered') AS delivered, count(*) FILTER (WHERE status = 'failed') AS failed, count(*) FILTER (WHERE status NOT IN ('delivered', 'failed')) AS pending "
        "FROM pb_webhook_deliveries WHERE created_at >= $2 GROUP BY 1", step, since)  # fmt: skip
    return {
        "window_minutes": minutes,
        "step_seconds": step,
        "runs": {
            "series": over_time(runs, "succeeded", "failed"),
            "total": sum(row["succeeded"] + row["failed"] for row in runs),
            "failed": sum(row["failed"] for row in runs),
            "previous": previous,
            "by_flow": flows,
            "by_trigger": triggers,
            "failures": [{**{k: v for k, v in row.items() if k != "last"}, "at": said(row["last"])} for row in failures],
        },
        "events": {"series": over_time(events, "events"), "total": sum(row["events"] for row in events), "top": names},
        "webhooks": {
            "series": over_time(calls, "delivered", "pending", "failed"),
            "total": sum(row["delivered"] + row["failed"] + row["pending"] for row in calls),
            "failed": sum(row["failed"] for row in calls),
        },
    }
