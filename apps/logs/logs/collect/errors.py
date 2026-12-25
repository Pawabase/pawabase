"""Grouping failures: a thousand copies of one problem are one line that can be resolved, and that opens again by itself if it comes back."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from typing import Any

import asyncpg

from logs.collect.describe import describe_error, fingerprint
from logs.collect.rollups import Row


@dataclass
class Failure:
    fingerprint: str
    kind: str  # request | log
    title: str
    service: str | None
    ts: dt.datetime
    sample: dict[str, Any] = field(default_factory=dict)


def from_request(row: Row) -> Failure | None:
    if row.status < 500:
        return None
    title = f"{row.method} {row.route} answered {row.status}"
    return Failure(fingerprint("request", row.service, row.method, row.route, row.status), "request", title, row.service, row.ts,
                   {"path": row.path, "status": row.status, "request_id": row.request_id, "duration_ms": row.duration_us / 1000})  # fmt: skip


def from_log(source: str, ts: dt.datetime, level: str, message: str, request_id: str | None) -> Failure | None:
    if level not in ("error", "critical", "fatal"):
        return None
    title, same = describe_error(message)
    return Failure(fingerprint("log", source, same), "log", title, source, ts, {"message": message[:4000], "request_id": request_id})


RECORD = """
INSERT INTO error_groups AS g (fingerprint, kind, title, service, n, first_seen, last_seen, sample)
SELECT * FROM unnest($1::text[], $2::text[], $3::text[], $4::text[], $5::bigint[], $6::timestamptz[], $7::timestamptz[], $8::jsonb[])
ON CONFLICT (fingerprint) DO UPDATE SET n = g.n + EXCLUDED.n, last_seen = greatest(g.last_seen, EXCLUDED.last_seen), sample = EXCLUDED.sample, title = EXCLUDED.title,
    status = CASE WHEN g.status = 'resolved' AND EXCLUDED.last_seen > g.resolved_at THEN 'open' ELSE g.status END,
    regressed_at = CASE WHEN g.status = 'resolved' AND EXCLUDED.last_seen > g.resolved_at THEN now() ELSE g.regressed_at END
RETURNING id, fingerprint
"""


async def record(conn: asyncpg.Connection, failures: list[Failure]) -> None:
    if not failures:
        return
    groups: dict[str, list[Failure]] = {}
    for failure in failures:
        groups.setdefault(failure.fingerprint, []).append(failure)
    keys = sorted(groups)  # one order for everyone, so two writers never wait on each other in a circle
    latest = {key: max(groups[key], key=lambda f: f.ts) for key in keys}
    rows = await conn.fetch(
        RECORD, keys, [latest[k].kind for k in keys], [latest[k].title for k in keys], [latest[k].service for k in keys],
        [len(groups[k]) for k in keys], [min(f.ts for f in groups[k]) for k in keys], [latest[k].ts for k in keys], [json.dumps(latest[k].sample) for k in keys],
    )  # fmt: skip
    hours: dict[tuple[int, dt.datetime], int] = {}
    for r in rows:
        for failure in groups[r["fingerprint"]]:
            key = (r["id"], failure.ts.replace(minute=0, second=0, microsecond=0))
            hours[key] = hours.get(key, 0) + 1
    ordered = sorted(hours)
    await conn.execute(
        "INSERT INTO error_hours (group_id, bucket, n) SELECT * FROM unnest($1::bigint[], $2::timestamptz[], $3::bigint[]) ON CONFLICT (group_id, bucket) DO UPDATE SET n = error_hours.n + EXCLUDED.n",
        [k[0] for k in ordered], [k[1] for k in ordered], [hours[k] for k in ordered],
    )  # fmt: skip
