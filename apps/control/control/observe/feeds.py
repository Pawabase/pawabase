"""The work records other services keep, read over HTTP: flowrun's jobs, flow runs, events, deliveries and schedules.

Every function answers :class:`Row` objects: the fields the service sent, its times as datetimes, missing ones ``None``. A service that cannot
be reached, or does not have the list, raises :class:`SourceDown`; who reads several of them carries on without that one.

``since``, ``updated_since``, ``request_id``, ``event_id`` and ``job_id`` are sent along so the service can answer only those rows, and applied
here as well, so a service that ignores them still gives the right answer, only slower. Lists come newest first.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Iterable
from datetime import datetime, timedelta
from typing import Any

import httpx

from control.container import Control
from control.observe.common import aware

#: Most rows one window reads: a busy environment is summarised from its newest ones.
ROW_CAP = 20_000
PAGE = 500
#: How long before a row failed it may have been made, when failures are read by the time they changed.
LONGEST_LIFE = timedelta(days=1)
TIMES = ("created_at", "updated_at", "started_at", "finished_at", "available_at", "last_run_at", "last_seen", "routed_at", "delivered_at", "next_attempt_at")
PATHS = {"jobs": "jobs", "flow_runs": "flow-runs", "events": "events", "webhook_deliveries": "webhook-deliveries", "schedules": "schedules", "webhooks": "webhooks"}
#: How many single rows are asked for at once.
TOGETHER = 10


class SourceDown(Exception):
    """A service could not say. ``service`` names it."""

    def __init__(self, service: str, reason: str) -> None:
        super().__init__(f"{service} could not be read: {reason}")
        self.service = service


class Row(dict):
    """One record as an object: ``row.status``. A field it does not have is ``None``."""

    def __getattr__(self, name: str) -> Any:
        return self.get(name)

    def dump(self) -> dict[str, Any]:
        return {key: value.isoformat() if isinstance(value, datetime) else value for key, value in self.items()}


def as_row(data: dict[str, Any]) -> Row:
    row = Row(data)
    if row.get("status") == "completed":
        row["status"] = "succeeded"
    for name in TIMES:
        row[name] = aware(row[name]) if row.get(name) is not None else None
    for name in ("queue", "job", "error", "duration_ms", "attempts", "target", "flow", "request_id", "job_id"):
        row.setdefault(name, None)
    return row


async def ask(n: Control, service: str, path: str, *, missing: Any = None, method: str = "GET", **kwargs: Any) -> Any:
    """A service's JSON answer. A 404 answers *missing* when one is given; anything else that is not a success raises :class:`SourceDown`."""
    try:
        reply = await n.call(service, method, path, **kwargs)
        if reply.status_code == 404 and missing is not None:
            return missing
        if reply.status_code >= 400:
            raise SourceDown(service, f"{method} {path} answered {reply.status_code}")
        return reply.json() if reply.content else {}
    except (httpx.HTTPError, ValueError) as exc:
        raise SourceDown(service, f"{type(exc).__name__}: {exc}") from exc


def _wanted(row: Row, since: datetime | None, updated_since: datetime | None, fields: dict[str, Any]) -> bool:
    if since is not None and row.created_at is not None and row.created_at < since:
        return False
    if updated_since is not None and (row.updated_at or row.created_at) is not None and (row.updated_at or row.created_at) < updated_since:
        return False
    return all(value is None or row.get(name) in (value if isinstance(value, tuple) else (value,)) for name, value in fields.items())


async def rows(
    n: Control, kind: str, *, since: datetime | None = None, updated_since: datetime | None = None, cap: int = ROW_CAP, include: str = "", **fields: Any
) -> list[Row]:
    """Rows of *kind* in *env*, newest first. *fields* keeps those with that value (or one of a tuple of values); ``None`` keeps all."""
    floor = since or (updated_since - LONGEST_LIFE if updated_since else None)
    params = {name: value for name, value in fields.items() if isinstance(value, str)}
    params |= {"since": since.isoformat()} if since else {}
    params |= {"updated_since": updated_since.isoformat()} if updated_since else {}
    params |= {"include": include} if include else {}
    found: list[Row] = []
    offset = 0
    while len(found) < cap and offset < ROW_CAP:
        answer = await ask(n, "flowrun", f"/platform/v1/{PATHS[kind]}", params={**params, "limit": str(PAGE), "offset": str(offset)})
        page = [as_row(item) for item in answer.get("data") or []]
        found += [row for row in page if _wanted(row, since, updated_since, fields)]
        offset += len(page)
        if len(page) < PAGE or (floor and page[-1].created_at and page[-1].created_at < floor):
            break
    return found[:cap]


async def count(n: Control, kind: str, *, since: datetime | None = None, **fields: str) -> int:
    """How many rows of *kind* match, counted by the service that holds them: nothing is sent over but the number."""
    params = {name: value for name, value in fields.items() if isinstance(value, str)}
    params |= {"since": since.isoformat()} if since else {}
    answer = await ask(n, "flowrun", f"/platform/v1/{PATHS[kind]}", params={**params, "count": "1"})
    return int(answer.get("total") or 0)


async def one(n: Control, kind: str, key: str) -> Row | None:
    """One row in full (a run with its steps and logs), or ``None``."""
    answer = await ask(n, "flowrun", f"/platform/v1/{PATHS[kind]}/{key}", missing=False)
    return as_row(answer) if answer else None


async def in_full(n: Control, runs: list[Row]) -> list[Row]:
    """Flow runs with their steps and logs, asked for one by one where the list left them out."""
    gate = asyncio.Semaphore(TOGETHER)

    async def fill(run: Row) -> Row:
        if "trace" in run and "logs" in run:
            return run
        async with gate:
            try:
                return await one(n, "flow_runs", run.id) or run
            except SourceDown:
                return run

    return list(await asyncio.gather(*(fill(run) for run in runs)))


async def workers(n: Control) -> list[Row]:
    """Queue workers and schedulers, as flowrun last saw them, each with ``alive``."""
    answer = await ask(n, "flowrun", "/platform/v1/workers")
    return [as_row(item) for item in answer.get("data") or []]


async def queue_depths(n: Control) -> dict[str, int]:
    answer = await ask(n, "flowrun", "/platform/v1/queues")
    return {item.get("queue") or item.get("name"): int(item.get("depth") or 0) for item in answer.get("data") or []}


async def job_metrics(n: Control, minutes: int) -> dict[str, Any]:
    """Flowrun's own totals for the last *minutes* (jobs, flow runs, webhook deliveries, per endpoint), counted in its database: a few numbers, not rows."""
    return await ask(n, "flowrun", "/internal/v1/metrics/jobs", params={"minutes": str(minutes)})


async def or_zero(work: Awaitable[int], down: set[str]) -> int:
    """A count, or 0 with the service noted in *down*."""
    try:
        return await work
    except SourceDown as exc:
        down.add(exc.service)
        return 0


async def or_empty(work: Awaitable[Iterable[Any]], down: set[str]) -> list[Any]:
    """What *work* answers, or nothing, with the service noted in *down*."""
    try:
        return list(await work)
    except SourceDown as exc:
        down.add(exc.service)
        return []
