"""Counting: what a batch of requests adds to the minute, hour and per-dimension rollups."""

from __future__ import annotations

import bisect
import datetime as dt
from collections import defaultdict
from typing import Any, NamedTuple

import asyncpg

from logs.store import lite
from logs.store.schema import BOUNDS_US, BUCKETS, LAT

#: How many different values of one dimension can be added in one batch. The rest is counted together, so a scan of random paths or a
#: flood from many addresses cannot grow the table without end.
MAX_NAMES = 200
OTHER = "(other)"


class Row(NamedTuple):
    """One request, in the order the ``requests`` table is written."""

    ts: dt.datetime
    method: str | None
    path: str
    status: int
    duration_us: int
    bytes_in: int
    bytes_out: int
    ip: str | None
    country: str | None
    service: str | None
    role: str | None
    key_id: str | None
    ua: str | None
    request_id: str | None
    route: str = ""
    agent: str = "none"
    origin_us: int | None = None


def bucket_of(duration_us: int) -> int:
    return bisect.bisect_left(BOUNDS_US, duration_us)


def names(row: Row) -> tuple[tuple[str, str], ...]:
    # a path nobody serves is one line, not one per guess
    route = f"{row.service or '-'} {row.method} {row.route if row.status != 404 else '(not found)'}"
    return (("route", route), ("ip", row.ip or "-"), ("key", row.key_id or "-"), ("country", row.country or "-"), ("status", str(row.status)), ("agent", row.agent))


def _fresh() -> list[Any]:
    return [0, 0, 0, 0, [0] * BUCKETS, 0, 0]


def fold(rows: list[Row]) -> dict[str, dict[tuple, list[Any]]]:
    """What *rows* add: ``minute``/``hour`` by (bucket, service, class), ``dim`` by (bucket, dimension, name).
    Each value is ``[n, duration, in, out, histogram, 4xx, 5xx]``."""
    out: dict[str, dict[tuple, list[Any]]] = {unit: defaultdict(_fresh) for unit in ("minute", "hour", "dim")}
    seen: dict[str, set[str]] = defaultdict(set)
    for row in rows:
        minute = row.ts.replace(second=0, microsecond=0)
        cls = row.status // 100
        targets = [("minute", (minute, row.service or "-", cls)), ("hour", (minute.replace(minute=0), row.service or "-", cls))]
        five = minute.replace(minute=minute.minute // 5 * 5)
        for dim, name in names(row):
            known = seen[dim]
            if name not in known:
                if len(known) >= MAX_NAMES:
                    name = OTHER
                else:
                    known.add(name)
            targets.append(("dim", (five, dim, name)))
        # an upgraded connection (a websocket) lasts as long as its client stays: that is not a response time
        slot = None if row.status == 101 else bucket_of(row.duration_us)
        for unit, key in targets:
            acc = out[unit][key]
            acc[0] += 1
            acc[2] += row.bytes_in
            acc[3] += row.bytes_out
            if slot is not None:
                acc[1] += row.duration_us
                acc[4][slot] += 1
            if cls == 4:
                acc[5] += 1
            elif cls == 5:
                acc[6] += 1
    return out


def _upsert(table: str, third: str, fourth: str, kind: str, extra: bool) -> str:
    keys = f"bucket, {third}, {fourth}"
    counts = ["n", "dur_us", "bytes_in", "bytes_out", *(["e4", "e5"] if extra else [])]
    types = ["timestamptz[]", "text[]", f"{kind}[]", "text[]", *["bigint[]"] * len(counts)]
    arrays = ", ".join(f"${i}::{t}" for i, t in enumerate(types, 1))
    lat = ", ".join(f"{table}.lat[{i}] + EXCLUDED.lat[{i}]" for i in range(1, BUCKETS + 1))
    return f"""INSERT INTO {table} ({keys}, lat, {", ".join(counts)})
        SELECT {keys}, string_to_array(lat, ',')::int[], {", ".join(counts)} FROM unnest({arrays}) AS t({keys}, lat, {", ".join(counts)})
        ON CONFLICT ({keys}) DO UPDATE SET lat = ARRAY[{lat}], {", ".join(f"{c} = {table}.{c} + EXCLUDED.{c}" for c in counts)}"""


def _upsert_one(table: str, third: str, fourth: str, extra: bool) -> str:
    """The same for SQLite, a row at a time: it has no arrays, so the histogram is a column for each bucket."""
    keys = ["bucket", third, fourth]
    counts = ["n", "dur_us", "bytes_in", "bytes_out", *(["e4", "e5"] if extra else []), *LAT]
    return f"""INSERT INTO {table} ({", ".join(keys + counts)}) VALUES ({", ".join(f"${i}" for i in range(1, len(keys + counts) + 1))})
        ON CONFLICT ({", ".join(keys)}) DO UPDATE SET {", ".join(f"{c} = {table}.{c} + EXCLUDED.{c}" for c in counts)}"""


UPSERTS = {"minute": _upsert("rollup_minute", "service", "cls", "smallint", False), "hour": _upsert("rollup_hour", "service", "cls", "smallint", False),
           "dim": _upsert("rollup_dim", "dim", "name", "text", True)}  # fmt: skip


UPSERTS_ONE = {"minute": _upsert_one("rollup_minute", "service", "cls", False), "hour": _upsert_one("rollup_hour", "service", "cls", False),
               "dim": _upsert_one("rollup_dim", "dim", "name", True)}  # fmt: skip


async def add(conn: asyncpg.Connection, rows: list[Row]) -> None:
    for unit, groups in fold(rows).items():
        if not groups:
            continue
        counts = (0, 1, 2, 3, 5, 6) if unit == "dim" else (0, 1, 2, 3)
        if isinstance(conn, lite.Connection):
            await conn.executemany(UPSERTS_ONE[unit], [(*key, *(v[i] for i in counts), *v[4]) for key, v in groups.items()])
            continue
        values = list(groups.values())
        columns = [[key[i] for key in groups] for i in range(3)]
        columns.append([",".join(map(str, v[4])) for v in values])
        columns += [[v[i] for v in values] for i in counts]
        await conn.execute(UPSERTS[unit], *columns)
