"""What other services know, read over HTTP. One that cannot be reached, or does not have the answer, raises :class:`SourceDown`; who reads several of
them carries on without that one."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from control.container import Control
from control.observe.common import aware

#: Most rows one window reads: a busy project is summarised from its newest ones.
ROW_CAP = 20_000
TIMES = ("created_at", "updated_at", "started_at", "finished_at", "available_at", "last_run_at", "last_seen", "routed_at", "delivered_at", "next_attempt_at")
#: How the functions are doing when the project has none.
NOTHING: dict[str, Any] = {
    "runs": {"total": 0, "failed": 0, "buckets": []}, "top": [], "failures": [], "work": {"finished": 0, "failed": 0, "waiting": 0},
    "deliveries": {"finished": 0, "failed": 0}, "webhooks": [], "failing_schedules": [], "counts": {"functions": 0, "webhooks": 0, "incoming": 0, "schedules": 0, "events": 0},
}  # fmt: skip


class SourceDown(Exception):
    """A service could not say. ``service`` names it."""

    def __init__(self, service: str, reason: str) -> None:
        super().__init__(f"{service} could not be read: {reason}")
        self.service = service


class Row(dict):
    """One record as an object: ``row.status``. A field it does not have is ``None``."""

    def __getattr__(self, name: str) -> Any:
        return self.get(name)


def as_row(data: dict[str, Any]) -> Row:
    row = Row(data)
    for name in TIMES:
        row[name] = aware(row[name]) if row.get(name) is not None else None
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


async def functions(n: Control, since: datetime, *, start: datetime | None = None, step: int = 3600) -> dict[str, Any]:
    """How functions, their queued work and the webhooks did from *since* on (functions/store.py, ``summary``): counts, not rows."""
    if not n.has("functions"):  # one this project left out is not one that is down
        return NOTHING
    params = {"since": since.isoformat(), "start": (start or since).isoformat(), "step": str(step)}
    return await ask(n, "functions", "/internal/v1/summary", params=params)


async def functions_lately(n: Control, minutes: int) -> dict[str, Any]:
    return await functions(n, datetime.now(UTC) - timedelta(minutes=minutes))
