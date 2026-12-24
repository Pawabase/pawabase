"""Reading what every service reports of the requests it served, into the request history and the per-minute counters.

``gatekit`` puts each request on the Redis stream ``pawabase:requests``. This reads them in batches under one consumer group, so several
control processes share the work and each request is kept once: a row's id is made from its place in the stream, and the counters move only for
rows that were new, in the same transaction. A batch is acknowledged after it is written.

Counters: ``pawabase.requests`` tagged by status class, whose value is the summed duration (so a window's average latency is
``value / count``), and ``pawabase.bandwidth`` tagged ``dir=in`` or ``dir=out``.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import secrets
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from gatekit.database import SQLITE, engine_of
from redis.exceptions import ResponseError
from tortoise.transactions import in_transaction

from control.container import Control
from control.observe.common import aware
from control.observe.requests.geo import CountryLocator
from control.platform.ids import ALPHABET, new_ulid

STREAM = "pawabase:requests"
GROUP = "control-observe"
REQUESTS_METRIC = "pawabase.requests"
BANDWIDTH_METRIC = "pawabase.bandwidth"
BATCH = 500
#: A batch another process read and never finished is taken over after this long.
CLAIM_AFTER_MS = 60_000
#: The services' own calls to one another are not an environment's traffic.
INTERNAL_PATHS = ("/platform/", "/ops/", "/admin/", "/internal/", "/access/")

logger = logging.getLogger("control.requests")

_LIMITS = {"request_id": 64, "service": 32, "method": 16, "route": 512, "started_at": 40, "role": 64, "user": 255, "ip": 64}
_INSERT = """
INSERT INTO pb_request_logs (id, created_at, updated_at, request_id, service, method, path, route, status, duration_ms, started_at,
    "role", "user", ip, country, user_agent, error, notes, bytes_in, bytes_out)
SELECT id, $2::timestamptz, $2::timestamptz, request_id, service, method, path, route, status, duration_ms, started_at,
    "role", "user", ip, country, user_agent, error, notes, bytes_in, bytes_out
FROM jsonb_to_recordset($1::jsonb) AS r(id text, request_id text, service text, method text, path text, route text, status int,
    duration_ms float8, started_at text, "role" text, "user" text, ip text, country text, user_agent text, error text, notes jsonb,
    bytes_in int8, bytes_out int8)
ON CONFLICT (id) DO NOTHING RETURNING id
"""
_COLUMNS = (
    "id", "request_id", "service", "method", "path", "route", "status", "duration_ms", "started_at", "role", "user", "ip", "country", "user_agent",
    "error", "notes", "bytes_in", "bytes_out",
)  # fmt: skip
_INSERT_SQLITE = f"""
INSERT INTO pb_request_logs (created_at, updated_at, {", ".join(f'"{name}"' for name in _COLUMNS)})
SELECT $2, $2, {", ".join(f"value ->> '$.{name}'" for name in _COLUMNS)} FROM json_each($1) WHERE true
ON CONFLICT (id) DO NOTHING RETURNING id
"""
_COUNT = """
INSERT INTO pb_metrics (id, created_at, updated_at, name, tags, "window", value, count)
VALUES ($1, $7, $7, $2, $3, $4, $5, $6)
ON CONFLICT (name, tags, "window") DO UPDATE SET value = pb_metrics.value + excluded.value, count = pb_metrics.count + excluded.count,
    updated_at = $7
"""


def row_id(entry: str) -> str:
    """A ULID made from a stream entry's id (``<milliseconds>-<sequence>``): the same each time it is read, and in the stream's order."""
    stamp, _, sequence = entry.partition("-")
    tail = int.from_bytes(hashlib.sha256(entry.encode()).digest()[:5], "big")
    value = (int(stamp) << 80) | ((int(sequence or 0) & 0xFFFFFFFFFF) << 40) | tail
    return "".join(ALPHABET[(value >> shift) & 31] for shift in range(125, -1, -5))


def is_internal(record: dict[str, Any]) -> bool:
    """Whether one service (or Studio's server) made the request for its own purposes."""
    return (
        record.get("role") == "service"
        and str(record.get("user_agent") or "").startswith("python-httpx/")
        and str(record.get("path") or "").startswith(INTERNAL_PATHS)
    )


class RequestIngest:
    def __init__(self, n: Control, locator: CountryLocator) -> None:
        self.n = n
        self.locator = locator
        self.consumer = f"control-{secrets.token_hex(4)}"
        self._ready = False
        self._lock = asyncio.Lock()

    def _row(self, entry: str, record: dict[str, Any]) -> dict[str, Any]:
        row = {name: record.get(name) for name in ("path", "user_agent", "error", "bytes_in", "bytes_out")}
        row |= {name: str(record[name])[:size] if record.get(name) is not None else None for name, size in _LIMITS.items()}
        notes = record.get("notes") or {}
        headers = {str(pair[0]).lower(): str(pair[1]) for pair in (notes.get("http") or {}).get("request_headers") or [] if len(pair) == 2}
        row |= {
            "id": row_id(entry),
            "request_id": row["request_id"] or "unknown",
            "status": int(record.get("status") or 0),
            "duration_ms": float(record.get("duration_ms") or 0),
            "started_at": row["started_at"] or datetime.now(UTC).isoformat(),
            "country": record.get("country") or self.locator.country(headers, row["ip"], peer=record.get("peer")),
            "notes": notes,
        }
        return row

    def _parse(self, entries: list[tuple[str, dict[str, str]]]) -> list[dict[str, Any]]:
        rows = []
        for entry, fields in entries:
            try:
                record = json.loads(fields["request"])
                if not is_internal(record):
                    rows.append(self._row(entry, record))
            except (KeyError, TypeError, ValueError, AttributeError):
                logger.warning("skipped a request record that is not readable: %s", entry)
        return rows

    async def store(self, rows: list[dict[str, Any]]) -> int:
        """Write *rows* and count them. Returns how many were new."""
        if not rows:
            return 0
        text = json.dumps(rows, default=str).replace("\\u0000", "")  # Postgres keeps no NUL in text
        now = datetime.now(UTC)
        async with in_transaction() as connection:
            written = {row["id"] for row in await connection.execute_query_dict(_INSERT_SQLITE if engine_of(connection) == SQLITE else _INSERT, [text, now])}
            counters: dict[tuple[str, str, datetime], list[float]] = defaultdict(lambda: [0.0, 0])
            for row in rows:
                if row["id"] not in written:
                    continue
                window = (aware(row["started_at"]) or datetime.now(UTC)).astimezone(UTC).replace(second=0, microsecond=0)
                moved = [(REQUESTS_METRIC, f"status={row['status'] // 100}xx", row["duration_ms"])]
                moved += [(BANDWIDTH_METRIC, f"dir={way}", row[f"bytes_{way}"]) for way in ("in", "out") if row[f"bytes_{way}"]]
                for name, tags, value in moved:
                    counter = counters[(name, tags, window)]
                    counter[0] += float(value)
                    counter[1] += 1
            for (name, tags, window), (value, count) in sorted(counters.items()):  # in one order, so two processes never wait on each other
                await connection.execute_query(_COUNT, [new_ulid(), name, tags, window, value, int(count), now])
        return len(written)

    async def _prepare(self) -> None:
        if self._ready:
            return
        try:
            await self.n.redis.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise
        self._ready = True

    async def _handle(self, entries: list[tuple[str, dict[str, str]]]) -> None:
        try:
            await self.store(self._parse(entries))
        except Exception:
            if len(entries) == 1:
                raise
            for entry in entries:  # one row the database refuses must not hold up the rest; it stays unacknowledged and is tried again
                with contextlib.suppress(Exception):
                    await self._handle([entry])
            return
        await self.n.redis.xack(STREAM, GROUP, *[entry for entry, _ in entries])

    async def read(self, *, block: int | None = None) -> int:
        """Store the next batch. Returns how many records it held."""
        await self._prepare()
        try:
            found = await self.n.redis.xreadgroup(GROUP, self.consumer, {STREAM: ">"}, count=BATCH, block=block)
        except ResponseError as exc:
            if "NOGROUP" in str(exc):  # Redis was emptied
                self._ready = False
                return 0
            raise
        entries = found[0][1] if found else []
        if entries:
            await self._handle(entries)
        return len(entries)

    async def drain(self) -> None:
        """Store everything waiting, so a page shows the requests made just before it."""
        if self.n.redis is None:
            return
        async with self._lock:
            try:
                for _ in range(20):
                    if await self.read() < BATCH:
                        return
            except Exception as exc:  # noqa: BLE001 - the history so far still answers
                logger.warning("could not read the newest requests: %s", exc)

    async def claim(self) -> None:
        """Take over batches whose reader died."""
        await self._prepare()
        claimed = await self.n.redis.xautoclaim(STREAM, GROUP, self.consumer, min_idle_time=CLAIM_AFTER_MS, count=BATCH)
        if entries := [entry for entry in claimed[1] if entry[1]]:
            await self._handle(entries)


async def loop(n: Control) -> None:
    """Keep reading, until cancelled."""
    if n.redis is None:
        return
    ingest: RequestIngest = n.observe.requests
    while True:
        try:
            await n.in_db(ingest.claim)
            for _ in range(30):
                await n.in_db(lambda: ingest.read(block=2000))
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - Redis or the database away: try again
            logger.warning("request reader: %s", exc)
            await asyncio.sleep(1)
