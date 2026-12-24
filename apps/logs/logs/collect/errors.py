"""Grouping failures: a thousand copies of one problem are one line that can be resolved, and that opens again by itself if it comes back."""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from typing import Any

import asyncpg

from logs.collect.describe import describe_error, fingerprint
from logs.collect.rollups import Row
from logs.store import lite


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


_RECORD = """
INSERT INTO error_groups AS g (fingerprint, kind, title, service, n, first_seen, last_seen, sample)
{rows}
ON CONFLICT (fingerprint) DO UPDATE SET n = g.n + EXCLUDED.n, last_seen = greatest(g.last_seen, EXCLUDED.last_seen), sample = EXCLUDED.sample, title = EXCLUDED.title,
    status = CASE WHEN g.status = 'resolved' AND EXCLUDED.last_seen > g.resolved_at THEN 'open' ELSE g.status END,
    regressed_at = CASE WHEN g.status = 'resolved' AND EXCLUDED.last_seen > g.resolved_at THEN now() ELSE g.regressed_at END
RETURNING id, fingerprint
"""
_HOURS = "INSERT INTO error_hours (group_id, bucket, n) {rows} ON CONFLICT (group_id, bucket) DO UPDATE SET n = error_hours.n + EXCLUDED.n"
# Postgres takes every row at once as arrays; SQLite has none and takes them one by one.
RECORD = _RECORD.format(rows="SELECT * FROM unnest($1::text[], $2::text[], $3::text[], $4::text[], $5::bigint[], $6::timestamptz[], $7::timestamptz[], $8::jsonb[])")
RECORD_ONE = _RECORD.format(rows="VALUES ($1, $2, $3, $4, $5, $6, $7, $8)")
HOURS = _HOURS.format(rows="SELECT * FROM unnest($1::bigint[], $2::timestamptz[], $3::bigint[])")
HOURS_ONE = _HOURS.format(rows="VALUES ($1, $2, $3)")


async def record(conn: asyncpg.Connection, failures: list[Failure]) -> None:
    if not failures:
        return
    groups: dict[str, list[Failure]] = {}
    for failure in failures:
        groups.setdefault(failure.fingerprint, []).append(failure)
    keys = sorted(groups)  # one order for everyone, so two writers never wait on each other in a circle
    latest = {key: max(groups[key], key=lambda f: f.ts) for key in keys}
    found = [(k, latest[k].kind, latest[k].title, latest[k].service, len(groups[k]), min(f.ts for f in groups[k]), latest[k].ts, json.dumps(latest[k].sample)) for k in keys]
    one_by_one = isinstance(conn, lite.Connection)
    rows = [await conn.fetchrow(RECORD_ONE, *values) for values in found] if one_by_one else await conn.fetch(RECORD, *map(list, zip(*found, strict=True)))
    hours: dict[tuple[int, dt.datetime], int] = {}
    for r in rows:
        for failure in groups[r["fingerprint"]]:
            key = (r["id"], failure.ts.replace(minute=0, second=0, microsecond=0))
            hours[key] = hours.get(key, 0) + 1
    counted = [(*key, hours[key]) for key in sorted(hours)]
    if one_by_one:
        await conn.executemany(HOURS_ONE, counted)
    else:
        await conn.execute(HOURS, *map(list, zip(*counted, strict=True)))
