"""How the functions, the queued work and the webhooks are doing, in one look."""

from __future__ import annotations

from typing import Any

from functions.container import Functions
from functions.store.database import per_step

COUNTS = """
SELECT (SELECT count(*) FROM functions) AS functions,
    (SELECT count(*) FROM webhooks) AS webhooks,
    (SELECT count(*) FROM incoming) AS incoming,
    (SELECT count(*) FROM triggers WHERE kind = 'schedule') AS schedules,
    (SELECT count(*) FROM triggers WHERE kind = 'event') AS events
"""
FAILING_SCHEDULES = """
SELECT DISTINCT t.function FROM triggers t WHERE t.kind = 'schedule' AND t.enabled = 1 AND (
    SELECT state FROM jobs WHERE trigger_id = t.id AND state IN ('done', 'failed') ORDER BY id DESC LIMIT 1
) = 'failed' ORDER BY 1
"""
FINISHED = "count(*) AS finished, sum(state = 'failed') AS failed FROM jobs WHERE state IN ('done', 'failed') AND created_at >= ?"


async def summary(f: Functions, since: str, start: str, step: int) -> dict[str, Any]:
    """Runs and queued work from *since* on, the runs also per *step* seconds; the busiest functions and latest failures from *start* on."""
    sql = f.db.sql
    buckets = await sql(
        f"SELECT {per_step('at')} AS t, count(*) AS runs, sum(failed) AS failed FROM runs WHERE at >= ? GROUP BY 1 ORDER BY 1",
        *(step, step, since),
    )
    done = {row.pop("kind"): row for row in await sql(f"SELECT kind, {FINISHED} GROUP BY kind", since)}
    none = {"finished": 0, "failed": 0}
    return {
        "runs": {"total": sum(row["runs"] for row in buckets), "failed": sum(row["failed"] for row in buckets), "buckets": buckets},
        "top": await sql("SELECT function AS name, count(*) AS count FROM runs WHERE at >= ? GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 6", start),
        "failures": await sql("SELECT id, function, status, at FROM runs WHERE failed = 1 AND at >= ? ORDER BY id DESC LIMIT 5", start),
        "work": {**done.get("function", none), "waiting": await f.jobs.waiting()},
        "deliveries": done.get("webhook", none),
        "webhooks": await sql(
            """
            SELECT target AS name, count(*) AS total, sum(state = 'failed') AS failed FROM jobs
            WHERE kind = 'webhook' AND state IN ('done', 'failed') AND created_at >= ? GROUP BY 1
            """,
            since,
        ),
        "failing_schedules": [row["function"] for row in await sql(FAILING_SCHEDULES)],
        "counts": (await sql(COUNTS))[0],
    }
