"""The pooler's own log, read as it grows. Every line is a log line from the service ``pgbouncer``; the ``stats:`` line it writes every few seconds
also becomes metrics, so Analytics can chart connections, waits and throughput.

PgBouncer writes plain text: ``2026-12-22 14:43:00.212 UTC [1] LOG stats: 10 xacts/s, 12 queries/s, ..., xact 10665 us, query 9131 us, wait 3976 us``.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
from typing import Any

import asyncpg

from logs.collect import postgres
from logs.collect.tail import grown
from logs.collect.live import Hub
from logs.settings import Settings

logger = logging.getLogger("logs.pgbouncer")
NAME = "pgbouncer"
LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:\.\d+)?) UTC \[(\d+)\] (\w+) (.*)$", re.S)
LEVELS = {"FATAL": "fatal", "ERROR": "error", "WARNING": "warning", "LOG": "info", "NOISE": "debug", "DEBUG": "debug"}
#: ``12 xacts/s`` and ``xact 10665 us`` in a stats line → the metric it becomes.
STATS = re.compile(r"(\d+) (xacts/s|queries/s|client parses/s|server parses/s|binds/s|client logins/s)|\b(in|out) (\d+) B/s|\b(xact|query|wait) (\d+) us")
NAMES = {"xacts/s": "xacts_per_s", "queries/s": "queries_per_s", "client parses/s": "client_parses_per_s", "server parses/s": "server_parses_per_s",
         "binds/s": "binds_per_s", "client logins/s": "logins_per_s", "in": "bytes_in_per_s", "out": "bytes_out_per_s",
         "xact": "xact_us", "query": "query_us", "wait": "wait_us"}  # fmt: skip


def parse(line: bytes) -> dict[str, Any] | list[dict[str, Any]] | None:
    """A log line as an event. The ``stats:`` line PgBouncer writes every few seconds is not a log line: it becomes one metric per figure."""
    m = LINE.match(line.decode("utf-8", "replace").strip())
    if not m:
        return None
    stamp, pid, severity, message = m.groups()
    when = dt.datetime.fromisoformat(stamp.replace(" ", "T")).replace(tzinfo=dt.UTC).isoformat()
    if message.startswith("stats:"):
        out = []
        for g in STATS.finditer(message):
            label, value = (g[2], g[1]) if g[2] else (g[3], g[4]) if g[3] else (g[5], g[6])
            out.append({"ts": when, "name": f"pgbouncer.{NAMES[label]}", "value": float(value)})
        return out
    return {"ts": when, "level": LEVELS.get(severity.upper(), "info"), "message": message, "fields": {"pid": int(pid)}}


async def run(pool: asyncpg.Pool, hub: Hub, settings: Settings) -> None:
    if not settings.pgbouncer_log:
        return
    seen = None
    while True:
        try:
            now = grown(settings.pgbouncer_log)
            if now != seen:
                while await postgres.step(pool, hub, settings, name=NAME, path=settings.pgbouncer_log, read=parse, source=NAME):
                    pass
                seen = now
        except Exception:  # noqa: BLE001 - try again next round
            logger.exception("reading the pooler log failed")
        await asyncio.sleep(postgres.PAUSE)
