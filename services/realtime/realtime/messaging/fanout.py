"""Delivering a message to every subscriber on every instance.

Realtime rooms are ``sillo-wire`` rooms: a :class:`~sillo_wire.Hub` owns the connections of this instance, with bounded per-peer queues
(a slow client never stalls a channel) and replayable history. With several instances a publication must reach peers on all of them, so
everything goes through Sillo's ``EventEmitter``: Redis pub/sub when ``redis_url`` is set (every instance receives each message and
delivers it to its own peers), in-process otherwise, which is right for a single instance.

Five kinds of envelope travel: ``message`` (a publication), ``presence`` (a join/leave diff that each instance also applies to its
presence replica), ``heartbeat`` (so other instances can tell this one is alive), and ``hello`` with its answer ``roster``: an instance that
just started asks who is present, and every other one answers with the members it owns.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from sillo.events import EventEmitter
from sillo_wire import Hub

from realtime.messaging.stats import Stats
from realtime.presence.registry import PresenceRegistry

logger = logging.getLogger("pawabase.realtime.fanout")

FANOUT_CHANNEL = "realtime.fanout"


class Fanout:
    def __init__(
        self,
        hub: Hub,
        emitter: EventEmitter,
        presence: PresenceRegistry,
        stats: Stats,
        *,
        heartbeat_interval: float,
        instance: str,
        publish_concurrency: int = 32,
    ) -> None:
        self.hub = hub
        self.emitter = emitter
        self.presence = presence
        self.stats = stats
        self.instance = instance
        #: Publishes to Redis in flight at once from this process. The rest wait their turn instead of each opening a connection.
        self._turn = asyncio.Semaphore(max(1, publish_concurrency))
        self.heartbeat_interval = heartbeat_interval
        self.resource_delivery = None
        self._beat: asyncio.Task[None] | None = None
        self.channel = FANOUT_CHANNEL
        self.emitter.on(self.channel, self._receive)

    async def start(self) -> None:
        await self.emitter.start()
        await self._send({"kind": "hello"})
        if self.heartbeat_interval > 0 and self._beat is None:
            self._beat = asyncio.create_task(self._heartbeat(), name="realtime-heartbeat")

    async def stop(self) -> None:
        if self._beat is not None:
            self._beat.cancel()
            with contextlib.suppress(BaseException):
                await self._beat
            self._beat = None
        await self.emitter.stop()

    async def _heartbeat(self) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_interval)
            try:
                await self.emitter.emit_async(
                    self.channel, {"kind": "heartbeat", "origin": self.instance}
                )
            except Exception:
                logger.warning("heartbeat was not sent", exc_info=True)

    # ── sending ──────────────────────────────────────────────────────────

    async def publish(
        self, channel: str, event: str, payload: Any, *, sender: str | None
    ) -> dict[str, Any]:
        message = {
            "type": "message",
            "id": uuid.uuid4().hex,
            "channel": channel,
            "event": event,
            "payload": payload,
            "from": sender,
            "sent_at": datetime.now(UTC).isoformat(),
        }
        self.stats.published(channel)
        await self._send({"kind": "message", "room": channel, "message": message})
        return {"id": message["id"], "channel": channel, "event": event}

    async def deliver_stored(self, channel: str, row: Any) -> dict[str, Any]:
        """Broadcast an already-persisted :class:`RealtimeMessage` row — the durable-channel counterpart of
        :meth:`publish`, reusing the row's own id instead of minting a fresh one, since this message already has
        a durable identity."""
        message = {
            "type": "message",
            "id": row.id,
            "channel": channel,
            "event": row.event,
            "payload": row.data,
            "from": row.sender,
            "sent_at": row.created_at.isoformat() if row.created_at else None,
        }
        self.stats.published(channel)
        await self._send({"kind": "message", "room": channel, "message": message})
        return {"id": message["id"], "channel": channel, "event": row.event}

    async def presence_diff(
        self,
        channel: str,
        *,
        joins: list[dict[str, Any]] | None = None,
        leaves: list[dict[str, Any]] | None = None,
    ) -> None:
        message = {
            "type": "presence_diff",
            "channel": channel,
            "joins": joins or [],
            "leaves": leaves or [],
        }
        await self._send({"kind": "presence", "room": channel, "message": message})

    async def _send(self, envelope: dict[str, Any]) -> None:
        async with self._turn:
            await self.emitter.emit_async(self.channel, {**envelope, "origin": self.instance})

    # ── receiving ────────────────────────────────────────────────────────

    async def _receive(self, envelope: Mapping[str, Any]) -> None:
        origin = str(envelope.get("origin") or "")
        self.presence.heard_from(origin)
        kind = envelope.get("kind") or "message"
        if kind == "heartbeat":
            return
        if kind == "hello":
            if origin != self.instance and (rooms := self.presence.roster()):
                await self._send({"kind": "roster", "rooms": rooms})
            return
        if kind == "roster":
            if origin != self.instance:
                for room, members in (envelope.get("rooms") or {}).items():
                    self.presence.apply(room, members, [], origin)
            return
        room = envelope.get("room")
        message = envelope.get("message")
        if not room or not isinstance(message, dict):
            return
        channel = str(room)
        if kind == "presence":
            # This instance already applied its own change when it made it; a replay of it would be a no-op anyway.
            if origin != self.instance:
                self.presence.apply(
                    room, message.get("joins") or [], message.get("leaves") or [], origin
                )
            self.stats.bump("presence_diffs")
            await self.hub.broadcast(room, message)
            return
        if channel.startswith("resource:"):
            # Resource records must never enter the unconditional room broadcast.
            if self.resource_delivery is None:
                logger.error("resource delivery authorization is not configured")
                return
            report = await self.resource_delivery(channel, message)
        else:
            report = await self.hub.broadcast(room, message)
        self.stats.delivery(
            channel,
            message.get("event"),
            report.delivered,
            report.dropped,
            report.failed,
            message.get("sent_at"),
        )
