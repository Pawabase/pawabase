"""The database's own log, read as it grows. Every line becomes a log line from the service ``postgres``, apart from tablo and the rest.

Postgres writes JSON lines (``log_destination = jsonlog``) to a file the logs service can read. The place reached is kept in ``tail_state``, so a
restart goes on where it stopped; when Postgres starts the file again (it truncates when it rotates) the reading starts at the top.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import re
from typing import Any

import asyncpg

from logs.collect import ingest
from logs.collect.tail import grown
from logs.collect.live import Hub
from logs.settings import Settings

logger = logging.getLogger("logs.postgres")
NAME = "postgres"
SOURCE = "postgres"
TOOK = re.compile(r"^duration: ([\d.]+) ms(?:\s+(?:statement|execute [^:]*|parse [^:]*|bind [^:]*): (.*))?$", re.S)
CHUNK = 2 * 1024 * 1024
PAUSE = 1.5
LEVELS = {"PANIC": "critical", "FATAL": "fatal", "ERROR": "error", "WARNING": "warning", "NOTICE": "info", "INFO": "info", "LOG": "info"}
#: What Postgres says besides the message, kept with the line.
FIELDS = (("user", "user"), ("dbname", "database"), ("pid", "pid"), ("application_name", "application"), ("backend_type", "backend"),
          ("remote_host", "client"), ("state_code", "state"), ("detail", "detail"), ("hint", "hint"), ("context", "context"), ("statement", "statement"),
          ("query_id", "query_id"))  # fmt: skip


def parse(line: bytes) -> dict[str, Any] | None:
    """One line of Postgres's JSON log as a log event, or ``None`` for a line that is not one."""
    try:
        d = json.loads(line)
        severity = str(d.get("error_severity") or "LOG").upper()
        stamp = str(d["timestamp"]).replace(" UTC", "+00:00").replace(" ", "T", 1)
        fields = {name: d[key] for key, name in FIELDS if d.get(key) not in (None, "", 0)}
        message = str(d.get("message") or "")
        took = TOOK.match(message)
        if took:  # a statement and how long it took: the time is a field, the statement is the message
            fields["duration_ms"] = float(took.group(1))
            if took.group(2):
                fields["statement"] = took.group(2)
                message = took.group(2)
        return {"ts": dt.datetime.fromisoformat(stamp).isoformat(), "level": "debug" if severity.startswith("DEBUG") else LEVELS.get(severity, "info"),
                "message": message, "fields": fields or None}
    except (ValueError, KeyError, TypeError, AttributeError):
        return None


async def step(pool: asyncpg.Pool, hub: Hub, settings: Settings, *, name: str = NAME, path: str | None = None, read=None, source: str = SOURCE) -> bool:
    """Read what has been added since last time. ``True`` when there may be more waiting. ``read`` turns a line into events (default: Postgres's JSON log)."""
    path = path or settings.postgres_log
    try:
        info = os.stat(path)
    except FileNotFoundError:
        return False
    at = await pool.fetchrow("SELECT inode, off FROM tail_state WHERE file = $1", name)
    offset = at["off"] if at and at["inode"] == info.st_ino and info.st_size >= at["off"] else 0
    if info.st_size <= offset:
        return False
    with open(path, "rb") as handle:
        handle.seek(offset)
        data = handle.read(CHUNK)
    cut = data.rfind(b"\n") + 1
    if not cut:  # a line still being written
        return False
    found: list[dict[str, Any]] = []
    for line in data[:cut].splitlines():
        got = (read or parse)(line)
        if got:
            found.extend(got if isinstance(got, list) else [got])
    events = [e for e in found if "value" not in e]
    await ingest.logs(pool, hub, source, events)
    await ingest.metrics(pool, source, [e for e in found if "value" in e])
    await pool.execute("INSERT INTO tail_state (file, inode, off) VALUES ($1, $2, $3) ON CONFLICT (file) DO UPDATE SET inode = $2, off = $3", name, info.st_ino, offset + cut)
    return info.st_size > offset + cut


async def run(pool: asyncpg.Pool, hub: Hub, settings: Settings) -> None:
    if not settings.postgres_log:
        return
    seen = None
    while True:
        try:
            now = grown(settings.postgres_log)
            if now != seen:
                while await step(pool, hub, settings):
                    pass
                seen = now
        except Exception:  # noqa: BLE001 - try again next round
            logger.exception("reading the database log failed")
        await asyncio.sleep(PAUSE)
