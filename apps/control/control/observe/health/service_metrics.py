"""One shape of health for every background service: how much was done, how much failed, what is waiting and for how long.

Each service already records its work (job runs, webhook deliveries, event logs, mail logs), so the figures are read from those records
rather than counted a second time. Every service answers the same fields, so Studio, the Advisor and alarms read them one way:

``total``, ``succeeded``, ``failed``, ``retrying``, ``failure_rate`` (percent of finished work), ``waiting`` (queued and not started),
``oldest_waiting_seconds`` (the age of the oldest waiting item, the clearest sign of a stuck queue).
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

from control.container import Control
from control.observe import feeds, mail

#: Job queues reported as services, by the name people know them by.
QUEUES = {
    "events": "Event processing",
    "flows": "Flows",
    "webhooks": "Webhook jobs",
    "mail": "Mail jobs",
}

#: What a message's status counts as.
MAIL = {"sent": "succeeded", "delivered": "succeeded", "bounced": "failed", "complained": "succeeded"}


def _shape(
    name: str,
    label: str,
    counts: dict[str, int],
    waiting: int,
    oldest: datetime | None,
    now: datetime,
) -> dict[str, Any]:
    succeeded, failed = counts.get("succeeded", 0), counts.get("failed", 0)
    finished = succeeded + failed
    return {
        "service": name,
        "label": label,
        "total": sum(counts.values()),
        "succeeded": succeeded,
        "failed": failed,
        "retrying": counts.get("retrying", 0),
        "failure_rate": round(100 * failed / finished, 1) if finished else 0.0,
        "waiting": waiting,
        "oldest_waiting_seconds": round((now - oldest).total_seconds()) if oldest else 0,
    }


def _counts(rows: list[Any], mapping: dict[str, str]) -> dict[str, int]:
    return dict(Counter(mapping.get(row.status, row.status) for row in rows))


async def service_health(n: Control, minutes: int = 60) -> list[dict[str, Any]]:
    """Every service's health over the last *minutes* in *env*. One whose service cannot be reached says so in ``unavailable``."""
    now = datetime.now(UTC)
    since = now - timedelta(minutes=minutes)
    down: set[str] = set()

    async def work(kind: str, waiting: tuple[str, ...]) -> tuple[list[Any], list[Any]]:
        """What was made in the window, and what is waiting however old it is."""
        recent = await feeds.or_empty(feeds.rows(n, kind, since=since), down)
        held = [await feeds.or_empty(feeds.rows(n, kind, status=status), down) for status in waiting]
        return recent, [row for rows in held for row in rows]

    def oldest(rows: list[Any]) -> datetime | None:
        return min((row.created_at for row in rows if row.created_at), default=None)

    out = []
    jobs, queued = await work("jobs", ("queued", "retrying"))
    for queue, label in QUEUES.items():
        waiting = [row for row in queued if row.queue == queue]
        out.append(_shape(queue, label, _counts([row for row in jobs if row.queue == queue], {"completed": "succeeded"}), len(waiting), oldest(waiting), now))

    deliveries, pending = await work("webhook_deliveries", ("pending", "retrying"))
    out.append(_shape("webhook_deliveries", "Webhook deliveries", _counts(deliveries, {"delivered": "succeeded"}), len(pending), oldest(pending), now))

    events = await feeds.or_empty(feeds.rows(n, "events", since=since), down)
    unrouted = [row for row in events if not row.routed_at]
    out.append(_shape("events", "Events", {"succeeded": len(events) - len(unrouted), "pending": len(unrouted)}, len(unrouted), oldest(unrouted), now))

    if n.has("mail"):
        try:
            sent = await mail.summary(n, since)
        except feeds.SourceDown as exc:
            down.add(exc.service)
            sent = feeds.Row(mail.NOTHING)
        counts: Counter[str] = Counter()
        for status, number in sent.by_status.items():
            counts[MAIL.get(status, status)] += number
        out.append(_shape("mail", "Mail", counts, sent.waiting, sent.oldest_waiting and datetime.fromisoformat(sent.oldest_waiting), now))
    for item in out:
        item["unavailable"] = ("mail" if item["service"] == "mail" else "flowrun") in down
    return out
