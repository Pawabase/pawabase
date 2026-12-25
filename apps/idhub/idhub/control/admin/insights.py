"""What Analytics shows about signing in, worked out by the database from the sign-in history."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from gatekit.database import epoch
from tortoise import connections

#: (a window up to this many minutes, seconds one point of its chart covers)
STEPS = ((15, 60), (60, 120), (360, 600), (1440, 1800), (10080, 6 * 3600), (20160, 12 * 3600))
LISTED = 8


def step_for(minutes: int) -> int:
    return next((step for upto, step in STEPS if minutes <= upto), 86400)


def said(seconds: float) -> str:
    return datetime.fromtimestamp(int(seconds), UTC).isoformat()


async def read(minutes: int) -> dict[str, Any]:
    db, step = connections.get("default"), step_for(minutes)
    now = datetime.now(UTC)
    since, before = now - timedelta(minutes=minutes), now - timedelta(minutes=2 * minutes)
    at = epoch(db, "created_at")

    async def rows(sql: str, *values: Any) -> list[dict[str, Any]]:
        return [dict(row) for row in (await db.execute_query(sql, list(values)))[1]]

    async def totals(start: datetime, end: datetime) -> dict[str, int]:
        [events] = await rows(
            "SELECT count(*) FILTER (WHERE success) AS sign_ins, count(*) FILTER (WHERE NOT success) AS failures, count(DISTINCT CASE WHEN success THEN user_id END) AS people "
            "FROM login_events WHERE kind = 'sign_in' AND created_at >= $1 AND created_at < $2", start, end)  # fmt: skip
        [people] = await rows("SELECT count(*) AS n FROM users WHERE deleted_at IS NULL AND created_at >= $1 AND created_at < $2", start, end)
        return {**events, "new_users": people["n"]}

    first = int(since.timestamp()) // step * step
    points = {t: {"t": said(t), "sign_ins": 0, "failures": 0, "new_users": 0} for t in range(first, int(now.timestamp()) + 1, step)}
    for row in await rows(
        f"SELECT CAST(floor({at} / $1) * $1 AS BIGINT) AS t, count(*) FILTER (WHERE success) AS sign_ins, count(*) FILTER (WHERE NOT success) AS failures "
        "FROM login_events WHERE kind = 'sign_in' AND created_at >= $2 GROUP BY 1", step, since):  # fmt: skip
        if row["t"] in points:
            points[row["t"]] |= {"sign_ins": row["sign_ins"], "failures": row["failures"]}
    for row in await rows(f"SELECT CAST(floor({at} / $1) * $1 AS BIGINT) AS t, count(*) AS n FROM users WHERE deleted_at IS NULL AND created_at >= $2 GROUP BY 1", step, since):
        if row["t"] in points:
            points[row["t"]]["new_users"] = row["n"]

    methods = await rows(
        "SELECT method, count(*) FILTER (WHERE success) AS sign_ins, count(*) FILTER (WHERE NOT success) AS failures, count(DISTINCT CASE WHEN success THEN user_id END) AS people "
        "FROM login_events WHERE kind = 'sign_in' AND created_at >= $1 GROUP BY method ORDER BY 2 DESC, method", since)  # fmt: skip
    reasons = await rows(
        f"SELECT coalesce(reason, kind) AS reason, count(*) AS n FROM login_events WHERE NOT success AND kind <> 'refresh' AND created_at >= $1 GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {LISTED}", since)  # fmt: skip
    addresses = await rows(
        f"SELECT ip, count(*) FILTER (WHERE NOT success) AS failures, count(*) FILTER (WHERE success) AS sign_ins, count(DISTINCT CASE WHEN success THEN NULL ELSE email END) AS accounts, max({at}) AS last "
        f"FROM login_events WHERE kind = 'sign_in' AND ip IS NOT NULL AND created_at >= $1 GROUP BY ip HAVING count(*) FILTER (WHERE NOT success) > 0 ORDER BY 2 DESC, ip LIMIT {LISTED}", since)  # fmt: skip
    hours = await rows(f"SELECT CAST(floor({at} / 3600) * 3600 AS BIGINT) AS t, count(*) AS n FROM login_events WHERE kind = 'sign_in' AND success AND created_at >= $1 GROUP BY 1 ORDER BY 1", since)
    return {
        "window_minutes": minutes,
        "step_seconds": step,
        "totals": await totals(since, now + timedelta(minutes=1)),
        "previous": await totals(before, since),
        "series": list(points.values()),
        "methods": methods,
        "reasons": reasons,
        "addresses": [{**row, "last": said(row["last"])} for row in addresses],
        "hours": [{"t": said(row["t"]), "n": row["n"]} for row in hours],
    }
