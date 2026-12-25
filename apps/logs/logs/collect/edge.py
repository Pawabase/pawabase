"""The edge's access log. The edge sends it in pieces as it grows; every line becomes a request row and moves the totals."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging

import asyncpg

from logs.collect import errors, rollups
from logs.collect.describe import agent_of, clean, route_of, scrub
from logs.collect.live import Hub
from logs.collect.rollups import Row
from logs.settings import Settings

logger = logging.getLogger("logs.edge")
#: Studio looking at a project is not the project's traffic.
OWN = ("/studio/", "/studio?")
INT = 2_147_483_647


def _time(text: str) -> dt.datetime:
    """Traefik writes nanoseconds; Python keeps microseconds."""
    return dt.datetime.fromisoformat(text[:26].rstrip("Z") + "+00:00")


#: Which service answers a path: the edge has one route for a whole project, and its front door picks the service (pawabase-instance deploy/front/routes.yml).
SERVICES = {"auth": "idhub", "platform": "idhub", ".well-known": "idhub", "admin": "idhub", "access": "idhub", "rest": "tablo", "schemas": "tablo", "storage": "storage_api", "files": "storage_api", "realtime": "realtime", "push": "realtime", "flows": "flowrun", "hooks": "flowrun", "ai": "ai",
            "ops": "control", "mail": "mail", "mcp": "control", "dashboards": "control", "docs": "control", "studio": "control", "status": "control"}  # fmt: skip


def service_of(path: str) -> str:
    return SERVICES.get(path.split("?", 1)[0].lstrip("/").split("/", 1)[0], "other")


def parse(line: bytes) -> Row | None:
    """One access-log line as a row, or ``None`` for lines that are not a routed request (Traefik's own, health checks, garbage)."""
    try:
        d = json.loads(line)
        router, host = d.get("RouterName") or "", d.get("RequestHost") or ""
        if not host or not router or router.endswith("@internal") or "DownstreamStatus" not in d or (d.get("RequestPath") or "").startswith(OWN + ("/healthz", "/logs/")):
            return None
        service = service_of(d.get("RequestPath") or "")
        if service == "tablo" and (d.get("ServiceName") or "").startswith("flowrun"):  # a route of your own lives under /rest/v1, and a flow answers it
            service = "flowrun"
        if service == "mail" and (d.get("ServiceName") or "").startswith("control"):  # secrets, domains and integrations are control's, under /mail/v1/manage
            service = "control"
        forwarded = (d.get("request_X-Forwarded-For") or "").split(",")[0].strip()
        path = clean(scrub(d.get("RequestPath") or ""), 500) or "/"
        ua = clean(d.get("request_User-Agent"), 300)
        return Row(
            ts=_time(d.get("StartUTC") or d["time"]), method=clean(d.get("RequestMethod"), 16), path=path, status=int(d["DownstreamStatus"]),
            duration_us=min(INT, int((d.get("Duration") or 0) / 1000)), bytes_in=max(0, int(d.get("RequestContentSize") or 0)), bytes_out=max(0, int(d.get("DownstreamContentSize") or 0)),
            ip=clean(forwarded or d.get("ClientHost"), 64), country=clean(d.get("request_Cf-Ipcountry") or d.get("request_CF-IPCountry"), 8), service=clean(service, 60),
            role=clean(d.get("request_X-Pb-Role"), 60), key_id=clean(d.get("request_X-Pb-Key"), 120), ua=ua,
            request_id=clean(d.get("request_X-Request-Id") or d.get("origin_X-Request-Id") or d.get("downstream_X-Request-Id"), 128),
            route=route_of(path), agent=agent_of(ua), origin_us=min(INT, int((d.get("OriginDuration") or 0) / 1000)),
        )  # fmt: skip
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        return None


def thin(rows: list[Row], cap: int = 0) -> list[Row]:
    """The rows worth keeping one by one: every failure, and of the successes about *cap* per batch, spread evenly. A flood cannot fill the
    table, and the rollups still count every request."""
    total = sum(1 for row in rows if row.status < 400)
    every = max(-(-total // cap) if cap else 1, 1)
    seen = 0
    keep = []
    for row in rows:
        if row.status < 400:
            seen += 1
            if (seen - 1) % every:
                continue
        keep.append(row)
    return keep


async def write(conn: asyncpg.Connection, rows: list[Row], cap: int = 0) -> None:
    if not rows:
        return
    await conn.copy_records_to_table("requests", records=thin(rows, cap), columns=Row._fields)
    await rollups.add(conn, rows)
    # a service may have told us who these were before the edge did
    await conn.execute("UPDATE requests AS r SET user_id = t.data->>'user' FROM traces t WHERE r.request_id = t.request_id AND r.user_id IS NULL AND t.data->>'user' IS NOT NULL AND r.request_id = ANY($1::text[])", [row.request_id for row in rows if row.request_id])
    await errors.record(conn, [f for f in map(errors.from_request, rows) if f])


async def receive(pool: asyncpg.Pool, hub: Hub, settings: Settings, edge: str, inode: int, start: int, end: int, lines: list[bytes]) -> int:
    """Store a piece of the front door's log file (bytes *start* to *end*) and return how far that file has been read. The rows and the position are saved
    together, so a piece read twice after a restart is recognised and counted once. """
    rows = await asyncio.to_thread(lambda: [r for r in map(parse, lines) if r])
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("INSERT INTO tail_state (file, inode, off) VALUES ($1, $2, 0) ON CONFLICT DO NOTHING", edge, inode)
        at = await conn.fetchrow("SELECT inode, off FROM tail_state WHERE file = $1 FOR UPDATE", edge)
        if at["inode"] == inode and start < at["off"]:
            return at["off"]
        await write(conn, rows, settings.max_ok_per_batch)
        await conn.execute("UPDATE tail_state SET inode = $2, off = $3 WHERE file = $1", edge, inode, end)
    for row in rows:
        if hub.wanted():
            hub.publish({"type": "request", **row._asdict(), "ts": row.ts.isoformat(), "duration_ms": round(row.duration_us / 1000, 2)})
    return end


async def position(pool: asyncpg.Pool, edge: str) -> dict[str, int] | None:
    at = await pool.fetchrow("SELECT inode, off FROM tail_state WHERE file = $1", edge)
    return dict(at) if at else None
