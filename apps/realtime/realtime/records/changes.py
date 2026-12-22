"""What realtime takes from the instance's event stream.

One process handles each event (they share the consumer group ``realtime``), so a change is counted and stored once; its publication then
reaches every process through the fan-out, and each delivers to the sockets it holds.
"""

from __future__ import annotations

import logging
from typing import Any

from realtime.connections.errors import PayloadTooLarge
from realtime.hub import Realtime
from realtime.platform.errors import QuotaExceeded
from realtime.records.visibility import PREFIX

logger = logging.getLogger("realtime.changes")

GROUP = "realtime"
#: How long a handled event is remembered, so one delivered twice is published once.
REMEMBERED_SECONDS = 3600
#: Definitions whose change alters a rule, a policy or what a record shows.
DEFINING = frozenset({"resource", "resources", "schema", "schemas", "policy", "policies", "database"})


class Changes:
    def __init__(self, realtime: Realtime, redis: Any, in_db: Any) -> None:
        self.realtime, self.redis, self.in_db = realtime, redis, in_db

    async def handle(self, event: dict[str, Any]) -> None:
        """Handle one event. Safe to call again with the same one."""
        type_, data = event.get("type") or "", event.get("data") or {}
        if not isinstance(data, dict):
            return
        if data.get("realtime") is True and isinstance(data.get("record"), dict):
            seen = f"realtime:event:{event.get('id')}"
            if self.redis is not None and await self.redis.exists(seen):
                return
            await self.record_changed(event.get("id"), data)
            if self.redis is not None:
                await self.redis.set(seen, "1", ex=REMEMBERED_SECONDS)
            return
        named = data.get("action") if type_ == "audit.recorded" else type_
        if str(named or "").split(".", 1)[0] not in DEFINING:
            return
        self.realtime.forget_rules()

    async def record_changed(self, event_id: str | None, data: dict[str, Any]) -> None:
        resource, change = str(data.get("resource")), str(data.get("change"))
        payload = {key: value for key, value in data.items() if key not in ("events", "realtime")}
        try:
            await self.realtime.publish(f"{PREFIX}{resource}", change, payload, client_msg_id=event_id)
        except (QuotaExceeded, PayloadTooLarge, PermissionError) as exc:  # the write already happened; trying again would not help
            logger.warning("could not publish %s.%s to realtime: %s", resource, change, exc)
