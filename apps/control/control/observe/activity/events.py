"""What control does with the instance's events: write the audit log, count what happened.

Reading an event twice changes nothing: both tables keep its id.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
from datetime import UTC, datetime
from typing import Any

from gatekit import consume
from gatekit.events import STREAM
from gatekit.kit import decode_event
from redis.exceptions import ResponseError
from tortoise.exceptions import IntegrityError

from control.container import Control
from control.observe.activity.models import ActivityEvent, AuditEntry
from control.observe.common import aware

logger = logging.getLogger("control.activity")

GROUP = "control-observe"
#: Definitions: a change to one is management (the audit log has it), not something the application did.
DEFINITIONS = frozenset(
    {
        "environment", "resources", "schemas", "transformers", "policies", "routes", "flows", "subscriptions", "webhooks", "schedules", "buckets", "inbound_hooks",
        "mail_templates", "secrets", "integrations", "dashboards", "agents", "connections", "keys", "domains", "knowledge_bases", "version", "realtime_channels",
    }
)  # fmt: skip


def counts(event: dict[str, Any]) -> bool:
    """Whether the event is something the application did, so it belongs in the event counts."""
    data = event.get("data") or {}
    kind = str(event.get("type") or "")
    if kind == "audit.recorded" or data.get("events") is False:
        return False
    return "record" in data or kind.partition(".")[0] not in DEFINITIONS


async def handle(event: dict[str, Any]) -> None:
    kind, data = str(event.get("type") or ""), event.get("data") or {}
    actor = str(event["actor"])[:255] if event.get("actor") else None
    try:
        if kind == "audit.recorded":
            if await AuditEntry.filter(event_id=event["id"]).exists():
                return
            await AuditEntry.create(
                event_id=event["id"], actor=actor, action=str(data.get("action") or "")[:100], target=str(data.get("target") or "")[:255],
                details=data.get("details") or {},
            )  # fmt: skip
        elif counts(event) and not await ActivityEvent.filter(event_id=event["id"]).exists():
            await ActivityEvent.create(
                event_id=event["id"], name=kind[:200], source=str(event.get("source") or "")[:32], actor=actor,
                occurred_at=aware(event.get("time")) or datetime.now(UTC),
            )  # fmt: skip
    except IntegrityError:  # another process wrote it meanwhile
        return


class EventReader:
    def __init__(self, n: Control) -> None:
        self.n = n
        self.consumer = f"control-{secrets.token_hex(4)}"
        self._lock = asyncio.Lock()
        self._ready = False

    async def prepare(self) -> None:
        """The group, made from the stream's start: what was published before control first ran is recorded too."""
        if self._ready:
            return
        try:
            await self.n.redis.xgroup_create(STREAM, GROUP, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise
        self._ready = True

    async def drain(self) -> None:
        """Record everything waiting, so a page shows the change made just before it."""
        if self.n.redis is None:
            return
        async with self._lock:
            try:
                await self.prepare()
                while found := await self.n.redis.xreadgroup(GROUP, self.consumer, {STREAM: ">"}, count=200):
                    for entry, fields in found[0][1]:
                        try:
                            await handle(decode_event(fields))
                        except Exception:
                            logger.exception("event %s could not be recorded; it will be retried", entry)
                            continue
                        await self.n.redis.xack(STREAM, GROUP, entry)
            except Exception as exc:  # noqa: BLE001 - what is recorded so far still answers
                logger.warning("could not read the newest events: %s", exc)


async def loop(n: Control) -> None:
    """Keep reading, until cancelled."""
    if n.redis is None:
        return
    reader: EventReader = n.observe.events
    while True:
        try:
            await reader.prepare()
            break
        except Exception as exc:  # noqa: BLE001 - Redis is not up yet
            logger.warning("event reader: %s", exc)
            await asyncio.sleep(1)

    async def recorded(event: dict[str, Any]) -> None:
        await n.in_db(lambda: handle(event))

    await consume(n.redis, GROUP, reader.consumer, recorded)
