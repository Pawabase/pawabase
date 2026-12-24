"""Finding requests and log lines. A search is words and ``field:value`` filters:

    status:5xx route:/rest/v1/orders/:id duration:>500 -country:US "connection reset"

A leading ``-`` excludes, ``*`` matches anything inside a value, commas list alternatives (``service:tablo,idhub``), numbers take ``>``, ``>=``, ``<``, ``<=``, and anything without a field is looked
for in the path (requests) or the message (logs). Every value is a query parameter; only names from the tables below reach the SQL.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

import asyncpg

from logs.read.stats import slot

TERM = re.compile(r'(-?)(?:([a-z_]+):)?(?:"([^"]*)"|(\S+))')
COMPARE = re.compile(r"^(>=|<=|>|<)(-?\d+(?:\.\d+)?)$")
REQUESTS = {"path": "path", "route": "route", "method": "method", "status": "status", "service": "service", "ip": "ip", "country": "country", "key": "key_id", "key_id": "key_id",
            "role": "role", "user": "user_id", "agent": "agent", "ua": "ua", "request_id": "request_id", "duration": "duration_us", "origin": "origin_us", "in": "bytes_in", "out": "bytes_out"}  # fmt: skip
LOGS = {"source": "source", "service": "source", "level": "level", "message": "message", "request_id": "request_id", "user": "user_id", "role": "role", "action": "action"}
NUMBERS = {"status": 1, "duration_us": 1000, "origin_us": 1000, "bytes_in": 1, "bytes_out": 1}  # what one unit of the search is in the column
CONTAINS = {"path", "ua", "message"}


class BadSearch(ValueError):
    pass


def like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_").replace("*", "%")


def compile(text: str, fields: dict[str, str], free: str, args: list[Any]) -> list[str]:
    """The conditions *text* stands for; their values are appended to *args*."""
    where = []

    def arg(value: Any) -> str:
        args.append(value)
        return f"${len(args)}"

    for minus, name, quoted, bare in TERM.findall(text or ""):
        value = quoted or bare
        if not value:
            continue
        if name and name not in fields:
            raise BadSearch(f"There is no field called {name}. Use one of: {', '.join(sorted(fields))}")
        column = fields.get(name, free)
        if column in NUMBERS:
            if column == "status" and re.fullmatch(r"[1-5]xx", value):
                low = int(value[0]) * 100
                clause = f"status BETWEEN {arg(low)} AND {arg(low + 99)}"
            else:
                found = COMPARE.match(value)
                op, number = found.groups() if found else ("=", value)
                try:
                    clause = f"{column} {op} {arg(int(float(number) * NUMBERS[column]))}"
                except (ValueError, OverflowError):
                    raise BadSearch(f"{name} needs a number, such as {name}:>500") from None
        elif column == "user_id" and value.lower() in ("none", "anonymous"):  # nobody was signed in
            clause = "user_id IS NULL"
        elif column in CONTAINS:
            clause = f"{column} ILIKE {arg('%' + like(value) + '%')}"
        elif "," in value and "*" not in value:  # any of several: service:tablo,idhub
            choices = [v.strip() for v in value.split(",") if v.strip()]
            clause = f"{column} = ANY({arg([v.upper() if column in ('method', 'country') else v.lower() if column == 'level' else v for v in choices])})"
        elif "*" in value:
            clause = f"{column} ILIKE {arg(like(value))}"
        else:
            clause = f"{column} = {arg(value.upper() if column in ('method', 'country') else value.lower() if column == 'level' else value)}"
        where.append(f"NOT coalesce({clause}, false)" if minus else clause)
    return where


def page(before: str | None, args: list[Any]) -> list[str]:
    if not before:
        return []
    ts, _, ident = before.partition("|")
    try:
        args += [dt.datetime.fromisoformat(ts), int(ident or 0)]
    except ValueError:
        raise BadSearch("before is not a position this service gave out") from None
    return [f"(ts, id) < (${len(args) - 1}, ${len(args)})"]


def listing(rows: list[asyncpg.Record], limit: int) -> tuple[list[asyncpg.Record], str | None]:
    more, rows = len(rows) > limit, rows[:limit]
    return rows, f"{rows[-1]['ts'].isoformat()}|{rows[-1]['id']}" if more else None


def show(r: asyncpg.Record) -> dict[str, Any]:
    return {**dict(r), "ts": r["ts"].isoformat(), "duration_ms": round(r["duration_us"] / 1000, 2), "origin_ms": round(r["origin_us"] / 1000, 2) if r["origin_us"] is not None else None}


async def requests(pool: asyncpg.Pool, since: dt.datetime, until: dt.datetime, text: str, limit: int, before: str | None = None, facets: bool = False) -> dict[str, Any]:
    args: list[Any] = [since, until]
    where = ["ts >= $1", "ts < $2", *compile(text, REQUESTS, "path", args)]
    base, count = " AND ".join(where), len(args)
    where += page(before, args)
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"SELECT * FROM requests WHERE {' AND '.join(where)} ORDER BY ts DESC, id DESC LIMIT {limit + 1}", *args)
        found: dict[str, list[dict[str, Any]]] = {}
        if facets:  # what else could narrow this down, from the newest matches
            columns = ("status", "method", "service", "route", "country", "agent")
            for r in await conn.fetch(f"WITH m AS (SELECT {', '.join(columns)} FROM requests WHERE {base} ORDER BY ts DESC LIMIT 10000), f AS ({' UNION ALL '.join(f"SELECT '{c}' AS field, CAST({c} AS text) AS value FROM m" for c in columns)}), c AS (SELECT field, value, count(*) AS n, row_number() OVER (PARTITION BY field ORDER BY count(*) DESC, value) AS at FROM f WHERE value IS NOT NULL GROUP BY 1, 2) SELECT field, value, n FROM c WHERE at <= 8 ORDER BY field, n DESC", *args[:count]):
                found.setdefault(r["field"], []).append({"value": r["value"], "n": r["n"]})
    rows, nxt = listing(rows, limit)
    return {"data": [show(r) for r in rows], "next": nxt, **({"facets": found} if facets else {})}


async def logs(pool: asyncpg.Pool, since: dt.datetime, until: dt.datetime, text: str, limit: int, before: str | None = None) -> dict[str, Any]:
    args: list[Any] = [since, until]
    where = ["ts >= $1", "ts < $2", *compile(text, LOGS, "message", args), *page(before, args)]
    async with pool.acquire() as conn:
        rows = await conn.fetch(f"SELECT id, ts, source, level, message, request_id, fields FROM logs WHERE {' AND '.join(where)} ORDER BY ts DESC, id DESC LIMIT {limit + 1}", *args)
    rows, nxt = listing(rows, limit)
    return {"data": [{**dict(r), "ts": r["ts"].isoformat(), "fields": json.loads(r["fields"]) if r["fields"] else None} for r in rows], "next": nxt}


async def trace(pool: asyncpg.Pool, request_id: str) -> dict[str, Any] | None:
    """Everything known about one request: what the edge saw, what each service did for it, and every line written while it ran."""
    async with pool.acquire() as conn:
        edge = await conn.fetch("SELECT * FROM requests WHERE request_id = $1 ORDER BY ts LIMIT 20", request_id)
        hops = await conn.fetch("SELECT ts, service, status, duration_ms, data FROM traces WHERE request_id = $1 ORDER BY ts LIMIT 100", request_id)
        lines = await conn.fetch("SELECT ts, source, level, message, fields FROM logs WHERE request_id = $1 ORDER BY ts LIMIT 500", request_id)
    if not (edge or hops or lines):
        return None
    return {"request_id": request_id, "requests": [show(r) for r in edge],
            "services": [{**dict(r), "ts": r["ts"].isoformat(), "data": json.loads(r["data"])} for r in hops],
            "logs": [{**dict(r), "ts": r["ts"].isoformat(), "fields": json.loads(r["fields"]) if r["fields"] else None} for r in lines]}  # fmt: skip


async def errors(pool: asyncpg.Pool, status: str, since: dt.datetime, limit: int) -> list[dict[str, Any]]:
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM error_groups WHERE ($1 = 'all' OR status = $1) AND last_seen >= $2 ORDER BY last_seen DESC LIMIT $3", status, since, limit)
        hours = await conn.fetch("SELECT group_id, bucket, n FROM error_hours WHERE group_id = ANY($1::bigint[]) AND bucket >= $2 ORDER BY bucket", [r["id"] for r in rows], since)
    series: dict[int, list[dict[str, Any]]] = {}
    for h in hours:
        series.setdefault(h["group_id"], []).append({"t": h["bucket"].isoformat(), "n": h["n"]})
    return [{**{k: v for k, v in r.items() if k != "fingerprint"}, "sample": json.loads(r["sample"]), "recent": sum(p["n"] for p in series.get(r["id"], [])), "series": series.get(r["id"], [])} for r in rows]


# One stream: every request and every line the services wrote, in the order they happened.
#: level → what it means for a request, and for a line.
LEVELS = {"error": ("status >= 500", "level IN ('error', 'critical', 'fatal')"), "warning": ("status BETWEEN 400 AND 499", "level IN ('warning', 'warn')"),
          "info": ("status < 400", "level NOT IN ('error', 'critical', 'fatal', 'warning', 'warn')")}  # fmt: skip
OF_REQUESTS = {**REQUESTS, "source": "service"}
STEPS = (10, 30, 60, 300, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400)
KINDS = {"log": (0, "logs"), "action": (0, "logs"), "request": (1, "requests")}  # the number breaks ties between two things at the same instant


def stream_parts(text: str) -> dict[str, tuple[str, str, str]]:
    """Which tables a search is about: ``{kind: (the search left for it, its level condition)}``. ``status:404`` can only be a request."""
    picked: dict[str, str] = {}
    rest, names = [], set()
    for term in TERM.finditer(text or ""):
        minus, name, quoted, bare = term.groups()
        if name in ("type", "level", "show") and not minus:
            picked[name] = (quoted or bare or "").lower()
            continue
        rest.append(term.group(0))
        if name:
            names.add(name)
    if picked.get("type") and picked["type"] not in KINDS:
        raise BadSearch("type is request, action or log")
    if picked.get("level") and picked["level"] not in LEVELS:
        raise BadSearch("level is error, warning or info")
    if unknown := names - OF_REQUESTS.keys() - LOGS.keys():
        raise BadSearch(f"There is no field called {sorted(unknown)[0]}. Use one of: {', '.join(sorted(OF_REQUESTS.keys() | LOGS.keys() | {'type'}))}")
    # show:request,tablo,idhub: the requests, and the lines of those services. Several at once; none given means everything.
    show = [item for item in picked.get("show", "").split(",") if item]
    if bad := [item for item in show if not re.fullmatch(r"[a-z_]+", item)]:
        raise BadSearch(f"show is a list of request and service names, not {bad[0]}")
    on = LEVELS.get(picked.get("level", ""), ("true", "true"))
    what = picked.get("type")
    found = {"request": (" ".join(rest), on[0], "true"), "log": (" ".join(rest), on[1], {"log": "action IS NULL", "action": "action IS NOT NULL"}.get(what, "true"))}
    found = {k: v for k, v in found.items() if what in (None, k) or (what == "action" and k == "log") if names <= (OF_REQUESTS if k == "request" else LOGS).keys()}
    if show:
        # Show narrows what the list holds, but not away from what was asked for: a search on a field only one kind has
        # (message:…, action:…, status:…) looks in that kind even when Show left it out.
        narrowed = dict(found)
        sources = [item for item in show if item != "request"]
        if "request" not in show:
            narrowed.pop("request", None)
        if not sources:
            narrowed.pop("log", None)
        elif "log" in narrowed:
            words, level, extra = narrowed["log"]
            narrowed["log"] = (words, level, f"({extra}) AND source IN ({', '.join(repr(item) for item in sources)})")
        if narrowed or not names:
            found = narrowed
        else:
            found = {kind: parts for kind, parts in found.items() if kind in ("request", "log")}
    return found


def stream_where(kind: str, text: str, level: str, extra: str, args: list[Any]) -> list[str]:
    fields, free = (OF_REQUESTS, "path") if kind == "request" else (LOGS, "message")
    return ["ts >= $1", "ts < $2", level, extra, *compile(text, fields, free, args)]


async def stream(pool: asyncpg.Pool, since: dt.datetime, until: dt.datetime, text: str, limit: int, before: str | None = None) -> dict[str, Any]:
    at: tuple[dt.datetime, int, int] | None = None
    if before:
        try:
            ts, rank, ident = before.split("|")
            at = (dt.datetime.fromisoformat(ts), int(rank), int(ident))
        except ValueError:
            raise BadSearch("before is not a position this service gave out") from None
    found: list[tuple[tuple[dt.datetime, int, int], dict[str, Any]]] = []
    async with pool.acquire() as conn:
        for kind, (words, level, extra) in stream_parts(text).items():
            rank, table = KINDS[kind]
            args: list[Any] = [since, until]
            where = stream_where(kind, words, level, extra, args)
            if at:
                args += [at[0], at[1], at[2]]
                n = len(args)
                where += [f"ts <= ${n - 2}", f"(ts, {rank}, id) < (${n - 2}::timestamptz, ${n - 1}::int, ${n}::bigint)"]
            for r in await conn.fetch(f"SELECT * FROM {table} WHERE {' AND '.join(where)} ORDER BY ts DESC, id DESC LIMIT {limit + 1}", *args):
                if kind == "request":
                    item = {**show(r), "kind": kind, "source": r["service"], "level": "error" if r["status"] >= 500 else "warning" if r["status"] >= 400 else "info"}
                else:
                    item = {"id": r["id"], "kind": "action" if r["action"] else "log", "ts": r["ts"].isoformat(), "source": r["source"], "level": r["level"], "message": r["message"], "request_id": r["request_id"], "fields": json.loads(r["fields"]) if r["fields"] else None, "user_id": r["user_id"], "role": r["role"], "action": r["action"]}
                found.append(((r["ts"], rank, r["id"]), item))
    found.sort(key=lambda f: f[0], reverse=True)
    shown = found[:limit]
    last = shown[-1][0] if len(found) > limit else None
    return {"data": [item for _, item in shown], "next": f"{last[0].isoformat()}|{last[1]}|{last[2]}" if last else None}


async def volume(pool: asyncpg.Pool, since: dt.datetime, until: dt.datetime, text: str) -> dict[str, Any]:
    """How many of the matches fell in each stretch of the window, by level."""
    span = (until - since).total_seconds()
    step = next((s for s in STEPS if span / s <= 62), STEPS[-1])
    start = int(since.timestamp()) // step * step
    points = {t: {"t": dt.datetime.fromtimestamp(t, dt.UTC).isoformat(), "info": 0, "warning": 0, "error": 0} for t in range(start, int(until.timestamp()), step)}
    async with pool.acquire() as conn:
        for kind, (words, level, extra) in stream_parts(text).items():
            args: list[Any] = [since, until]
            which = 0 if kind == "request" else 1
            sums = ", ".join(f"count(*) FILTER (WHERE {LEVELS[name][which]}) AS {name}" for name in LEVELS)
            for r in await conn.fetch(f"SELECT {slot("ts", step)} AS t, {sums} FROM {KINDS[kind][1]} WHERE {' AND '.join(stream_where(kind, words, level, extra, args))} GROUP BY 1", *args):
                if r["t"] in points:
                    for name in LEVELS:
                        points[r["t"]][name] += r[name]
    return {"step_seconds": step, "total": sum(p[n] for p in points.values() for n in LEVELS), "series": list(points.values())}
