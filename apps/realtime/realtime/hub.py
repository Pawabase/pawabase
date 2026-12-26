"""The realtime hub's shared state for one process: the pieces in this package, composed.

``Realtime`` owns no logic of its own that a smaller piece could hold. It wires :class:`ConfigStore` (rules), :class:`Authorizer` (decisions),
:class:`Fanout` (delivery across instances), :class:`PresenceRegistry` (who is here), :class:`EventForwarder` (publications to functions) and the
connection table together, and runs the housekeeping that needs all of them at once.
"""

from __future__ import annotations

import contextlib
import logging
import uuid
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

from sillo.events import EventEmitter
from sillo.exceptions import HTTPException
from sillo_wire import Hub, MemoryBacklog
from sillo_wire.envelope import DeliveryReport, Envelope

from realtime.channels.authorizer import Authorizer
from realtime.channels.names import check_event
from realtime.channels.rules import ChannelConfig, ChannelRule, build_config
from realtime.channels.store import ConfigStore
from realtime.connections.connection import EXPIRY_WARNING, Connection
from realtime.connections.errors import (
    CapacityError,
    ChannelFull,
    ChannelRateLimited,
)
from realtime.connections.identity import Identity, anonymous, identify
from realtime.connections.limits import Quota, Strikes, TokenBucket
from realtime.messaging.fanout import Fanout
from realtime.messaging.forward import EventForwarder, Forwarded
from realtime.messaging.persistence import durable_history, purge_expired, store_durable
from realtime.messaging.stats import Stats
from realtime.platform.cluster import Cluster
from realtime.platform.errors import QuotaExceeded, allowance
from realtime.presence.registry import Member, PresenceRegistry
from realtime.records.live import LiveQueries
from realtime.records.visibility import PREFIX, visible_message
from realtime.settings import Settings
from realtime.usage.meter import MESSAGES

logger = logging.getLogger("pawabase.realtime")

#: Publish-rate buckets kept at once; past this the least recently used caller starts afresh.
MAX_PUBLISH_BUCKETS = 20000
#: Redis/quota key for the instance-wide connection ceiling.
INSTANCE_CONNECTIONS = "instance"


class Realtime:
    """Everything the realtime hub knows and does."""

    def __init__(self, settings: Settings, *, platform: Any, cluster: Cluster | None = None) -> None:
        self.settings = settings
        self.platform = platform
        self.cluster = cluster or Cluster()
        #: This process's name in presence and the fan-out.
        self.instance = uuid.uuid4().hex[:12]
        self.stats = Stats()
        self.backlog = MemoryBacklog(capacity_bytes=settings.history_bytes)
        self.hub = Hub(backlog=self.backlog)
        backend = "redis" if settings.redis_url else "memory"
        self.emitter = EventEmitter(
            backend, **({"url": settings.redis_url, "max_connections": settings.redis_max_connections} if settings.redis_url else {})
        )
        self.presence = PresenceRegistry(self.instance, ttl=settings.presence_ttl)
        self.fanout = Fanout(
            self.hub,
            self.emitter,
            self.presence,
            self.stats,
            heartbeat_interval=settings.heartbeat_interval,
            instance=self.instance,
            publish_concurrency=settings.publish_concurrency,
        )
        self.fanout.resource_delivery = self._deliver_resource
        self.store = ConfigStore(
            platform.realtime_settings, ttl=settings.config_ttl, stale_ttl=settings.stale_config_ttl
        )
        self.authorizer = Authorizer(self.store, settings, self.stats)
        self.forwarder = EventForwarder(
            platform.emit_event, self.stats, size=settings.forward_queue_size
        )
        self.live = LiveQueries(
            platform,
            max_per_connection=settings.max_live_queries,
            debounce=settings.live_query_debounce,
            stats=self.stats,
        )
        self.cluster.on("realtime.rules.forget", lambda payload: self.drop_cached())
        self.connections: dict[str, Connection] = {}
        self._instance_quota = Quota(settings.max_connections)
        self._identity_quota = Quota(settings.max_connections_per_identity)
        self._rules_version: int | None = None
        #: One bucket per (channel, caller) for channels whose rule sets ``publish_rate_limit``; oldest dropped first.
        self._publish_buckets: OrderedDict[tuple[str, str], TokenBucket] = OrderedDict()
        self._draining = False

    # ── lifecycle ────────────────────────────────────────────────────────

    async def start(self) -> None:
        await self.cluster.start()
        await self.fanout.start()
        self.forwarder.start()

    async def stop(self) -> None:
        await self.drain()
        await self.forwarder.stop(self.settings.drain_grace)
        await self.hub.close()
        await self.fanout.stop()
        await self.cluster.stop()

    @property
    def draining(self) -> bool:
        return self._draining

    async def drain(self) -> None:
        """Tell every client to reconnect elsewhere, and refuse new connections. Used on shutdown."""
        self._draining = True
        for connection in list(self.connections.values()):
            with contextlib.suppress(Exception):
                await connection.peer.send({"type": "going_away", "retry_after": 1})

    # ── read-only views kept for callers that inspect the service ───────

    @property
    def errors(self):
        return self.stats.errors

    @property
    def recent(self):
        return self.stats.recent

    # ── configuration and decisions ──────────────────────────────────────

    _build_config = staticmethod(build_config)

    async def config(self) -> ChannelConfig:
        return await self.store.get()

    async def authorize(
        self,
        channel: str,
        action: str,
        *,
        auth: Mapping[str, Any],
        credential: Mapping[str, Any],
        payload: Any = None,
    ) -> ChannelRule:
        """Decide *action* (``subscribe``, ``publish``, ``presence``) on *channel*. See :meth:`Authorizer.authorize`."""
        return await self.authorizer.authorize(
            channel, action, auth=auth, credential=credential, payload=payload
        )

    async def identify(self, token: str | None, ip: str | None = None) -> Identity:
        return await identify(self.platform.kit, token, ip)

    # ── publication ──────────────────────────────────────────────────────

    async def publish(
        self,
        channel: str,
        event: str,
        payload: Any,
        *,
        sender: str | None = None,
        client_msg_id: str | None = None,
    ) -> dict[str, Any]:
        """Deliver to every subscriber on every instance.

        A durable channel's publish is written to :class:`RealtimeMessage` first. When *client_msg_id* names a
        publish already stored for this channel, nothing is delivered again — the caller's retry gets back the
        same stored message, not a second delivery (idempotent publish, guaranteed only for durable channels;
        an ephemeral or plain channel has no durable store to dedupe against, so a retry there is a second
        delivery, same as it always was — see the module docstring's note on documented delivery scopes).
        """
        self.authorizer.check_payload(payload)
        event = check_event(event)
        await self.platform.usage.consume(await self.platform.limits(), MESSAGES)
        config = await self.store.get()
        rule = config.rule_for(channel)
        if rule.durable:
            retention = rule.retention_seconds or self.settings.realtime_retention_seconds
            row, created = await self.platform.in_db(
                lambda: store_durable(channel, event, payload, client_msg_id=client_msg_id, sender=sender, retention_seconds=retention)
            )
            if not created:
                return {"id": row.id, "channel": channel, "event": event, "duplicate": True}
            await self.fanout.deliver_stored(channel, row)
            return {"id": row.id, "channel": channel, "event": event}
        return await self.fanout.publish(channel, event, payload, sender=sender)

    def check_publish_rate(self, channel: str, caller: str, rule: ChannelRule) -> None:
        """Spend one publish from *caller*'s allowance on *channel*, or raise :class:`ChannelRateLimited`.

        Only rules with ``publish_rate_limit`` count; the burst is one second's worth, so a client can send its rate at once and no
        more. Callers are a connection id or, over HTTP, the person or key that sent it.
        """
        rate = rule.publish_rate_limit
        if not rate:
            return
        key = (channel, caller)
        bucket = self._publish_buckets.get(key)
        if bucket is None or bucket.rate != rate:
            bucket = self._publish_buckets[key] = TokenBucket(rate, rate)
            while len(self._publish_buckets) > MAX_PUBLISH_BUCKETS:
                self._publish_buckets.popitem(last=False)
        else:
            self._publish_buckets.move_to_end(key)
        if not bucket.take():
            self.stats.bump("rate_limited")
            raise ChannelRateLimited(channel, rate)

    def forward(self, connection: Connection, channel: str, event: str, payload: Any) -> bool:
        """Offer a client publication to functions, as an event. Never waits; see :class:`EventForwarder`."""
        return self.forwarder.submit(
            Forwarded(channel, event, payload, connection.user_id)
        )

    # ── presence ─────────────────────────────────────────────────────────

    def presence_members(self, channel: str) -> list[dict[str, Any]]:
        return self.presence.members(channel)

    async def track(
        self, connection: Connection, channel: str, meta: dict[str, Any]
    ) -> dict[str, Any]:
        self.authorizer.check_payload(
            meta, what="presence meta", limit=self.settings.max_presence_bytes
        )
        member = Member(connection.id, connection.user_id, meta, instance=self.instance)
        self.presence.join(channel, member)
        entry = member.public()
        await self.fanout.presence_diff(channel, joins=[entry])
        return entry

    async def untrack(self, connection: Connection, channel: str) -> None:
        member = self.presence.leave(channel, connection.id)
        if member is not None:
            await self.fanout.presence_diff(channel, leaves=[member.public()])

    # ── connections ──────────────────────────────────────────────────────

    def new_connection(self, connection: Connection) -> Connection:
        """Give a connection its rate budget. Called before :meth:`admit`."""
        if self.settings.rate_per_second > 0:
            connection.bucket = TokenBucket(self.settings.rate_per_second, self.settings.rate_burst)
            connection.strikes = Strikes(self.settings.abuse_strikes)
        return connection

    async def _take(self, quota: Quota, kind: str, key: str) -> bool:
        """One slot of *quota* for *key*: across every server process when there are several, else in this one."""
        processes = self.cluster
        if processes.active and quota.ceiling > 0:
            taken = await processes.acquire(f"realtime:{kind}:{key}", quota.ceiling)
            if taken is not None:
                if taken:
                    quota.hold(key, shared=True)
                return taken
        return quota.acquire(key)

    async def _give(self, quota: Quota, kind: str, key: str) -> None:
        if quota.release(key):
            await self.cluster.release(f"realtime:{kind}:{key}")

    async def admit(self, connection: Connection) -> None:
        """Count a connection against the instance's and its person's ceilings. Raises :class:`CapacityError`."""
        if not await self._take(self._instance_quota, "connections", INSTANCE_CONNECTIONS):
            raise CapacityError("instance", self.settings.max_connections)
        if connection.user_id:
            key = connection.user_id
            if not await self._take(self._identity_quota, "identity", key):
                await self._give(self._instance_quota, "connections", INSTANCE_CONNECTIONS)
                raise CapacityError("identity", self.settings.max_connections_per_identity)
            connection.held_identity = key
        self.connections[connection.id] = connection
        self.stats.bump("connections_total")

    def register(self, connection: Connection) -> None:
        """Admit a connection, ignoring ceilings. For callers that have already decided to accept it."""
        self.connections[connection.id] = connection
        self.stats.bump("connections_total")

    async def reauthenticate(self, connection: Connection, token: str | None) -> Identity:
        """Switch a connection to the caller *token* proves. Raises :class:`TokenInvalid` or :class:`CapacityError`; on either the
        connection keeps acting as before."""
        who = await self.identify(token, connection.ip)
        new_key = who.user_id
        if new_key != connection.held_identity:
            if new_key and not await self._take(self._identity_quota, "identity", new_key):
                raise CapacityError("identity", self.settings.max_connections_per_identity)
            if connection.held_identity:
                await self._give(self._identity_quota, "identity", connection.held_identity)
            connection.held_identity = new_key
        connection.auth, connection.user_id, connection.token_exp = (
            who.auth,
            who.user_id,
            who.expires_at,
        )
        connection.token = token or None
        connection.warned_expiry = False
        connection.peer.identity = who.user_id
        self.live.refresh(connection)
        return who

    async def join(
        self, connection: Connection, channel: str, rule: ChannelRule | None = None
    ) -> None:
        if (
            len(connection.channels) >= self.settings.max_channels
            and channel not in connection.channels
        ):
            raise PermissionError(
                f"a connection may join at most {self.settings.max_channels} channels"
            )
        if channel not in connection.channels:
            await self._check_channel_quota(connection, channel)
            if rule is None:
                rule = (await self.store.get()).rule_for(channel)
            # Counted on this instance, like the plan's channel quota: each instance holds its own subscribers.
            limit = rule.subscription_limit
            if limit and self.hub.count(channel) >= limit:
                raise ChannelFull(channel, limit)
        await self.hub.join(connection.peer, channel)
        connection.channels.setdefault(channel, {})

    async def _check_channel_quota(self, connection: Connection, channel: str) -> None:
        """Refuse a channel no one in the project has open yet when the plan's ``max_realtime_channels`` are all in use.

        Counted on this instance: with several realtime instances each enforces the limit for the connections it holds.
        """
        allowed = allowance(await self.platform.limits(), "max_realtime_channels")
        if not allowed:
            return
        in_use = {name for other in self.connections.values() for name in other.channels}
        if channel not in in_use and len(in_use) >= allowed:
            raise PermissionError(QuotaExceeded("max_realtime_channels", allowed, len(in_use)).message)

    async def leave(self, connection: Connection, channel: str) -> None:
        await self.hub.leave(connection.peer, channel)
        if connection.channels.pop(channel, None) is not None:
            await self.untrack(connection, channel)

    async def disconnect(self, connection: Connection) -> None:
        # The socket loop and the pruner can both end a connection, so this is safe to run twice: quotas are released once.
        self.live.drop(connection)
        if self.connections.pop(connection.id, None) is not None:
            await self._give(self._instance_quota, "connections", INSTANCE_CONNECTIONS)
            if connection.held_identity:
                held, connection.held_identity = connection.held_identity, None
                await self._give(self._identity_quota, "identity", held)
        for channel in list(connection.channels):
            with contextlib.suppress(Exception):
                await self.leave(connection, channel)
        with contextlib.suppress(Exception):
            await self.hub.disconnect(connection.peer)

    async def _know(self, resource: str) -> None:
        """Make sure the definition held here is not older than the change about to be delivered."""
        try:
            await self.platform.expect_realtime(resource)
        except Exception:  # noqa: BLE001 - delivery checks the definition itself and sends nothing without one
            logger.warning("could not check the definition of %s", resource, exc_info=True)

    async def _deliver_resource(self, channel, message):
        envelope = Envelope(payload=message, room=channel)
        await self.backlog.append(envelope)
        resource = channel.removeprefix(PREFIX)
        await self._know(resource)
        delivered = dropped = failed = 0
        rows: dict[Any, Any] = {}
        for connection in list(self.connections.values()):
            if channel not in connection.channels:
                continue
            try:
                remaining = connection.expires_in()
                if remaining is not None and remaining <= 0:
                    continue
                await self.authorize(
                    channel,
                    "subscribe",
                    auth=connection.auth,
                    credential=connection.credential,
                )
                visible = await visible_message(
                    self.platform, channel, message, connection.auth, connection.credential, rows
                )
                if visible is not None:
                    if connection.peer.offer(
                        Envelope(payload=visible, room=envelope.room, seq=envelope.seq)
                    ):
                        delivered += 1
                    else:
                        dropped += 1
            except PermissionError:
                continue
            except Exception:
                failed += 1
                logger.exception("resource message authorization/delivery failed for %s", channel)
        self.live.changed(resource)
        return DeliveryReport(delivered=delivered, dropped=dropped, failed=failed)

    async def history(
        self, channel: str, limit: int = 50, *, auth=None, credential=None
    ) -> list[dict[str, Any]]:
        limit = max(1, min(limit, self.settings.max_history))
        config = await self.store.get()
        if config.rule_for(channel).durable:
            messages = await self.platform.in_db(lambda: durable_history(channel, limit))
        else:
            envelopes = await self.hub.history(channel, limit=limit)
            messages = [
                {**envelope.payload, "seq": envelope.seq}
                for envelope in envelopes
                if isinstance(envelope.payload, dict) and envelope.payload.get("type") == "message"
            ]
        if channel.startswith(PREFIX):
            if auth is None or credential is None:
                return []  # no ambient service bypass for raw history readers
            visible = []
            rows: dict[Any, Any] = {}
            for message in messages:
                item = await visible_message(self.platform, channel, message, auth, credential, rows)
                if item is not None:
                    visible.append(item)
            return visible
        return messages

    # ── housekeeping ─────────────────────────────────────────────────────

    async def sweep(self) -> dict[str, int]:
        """One housekeeping pass: idle peers, stale presence, expiring tokens, changed rules. Returns what it did, for tests and logs."""
        done = {
            "pruned": 0,
            "presence_expired": 0,
            "tokens_expired": 0,
            "revalidated": 0,
            "durable_expired": 0,
        }
        with contextlib.suppress(Exception):
            done["durable_expired"] = await self.platform.in_db(purge_expired)
        for peer in await self.hub.prune():
            connection = self.connections.get(str(peer.id))
            if connection is not None:
                await self.disconnect(connection)
                done["pruned"] += 1
        for room, members in self.presence.expire().items():
            done["presence_expired"] += len(members)
            await self.hub.broadcast(
                room, {"type": "presence_diff", "channel": room, "joins": [], "leaves": members}
            )
        for connection in list(self.connections.values()):
            remaining = connection.expires_in()
            if remaining is None:
                continue
            if remaining <= 0:
                await self._demote(connection)
                done["tokens_expired"] += 1
            elif remaining <= EXPIRY_WARNING and not connection.warned_expiry:
                connection.warned_expiry = True
                with contextlib.suppress(Exception):
                    await connection.peer.send(
                        {"type": "token_expiring", "expires_in": max(1, round(remaining))}
                    )
        if self.connections:
            done["revalidated"] += await self._check_rules()
        return done

    async def _check_rules(self) -> int:
        """If the rules changed since last looked at, re-check every subscription."""
        try:
            version = (await self.store.get()).version
        except Exception:
            return 0
        previous = self._rules_version
        self._rules_version = version
        if previous is None or previous == version:
            return 0
        revoked = 0
        for connection in list(self.connections.values()):
            revoked += await self.revalidate(connection)
        return revoked

    async def revalidate(self, connection: Connection) -> int:
        """Re-check what *connection* is subscribed to against the current rules, and close the channels it may no longer use."""
        revoked = 0
        for channel in list(connection.channels):
            try:
                await self.authorize(
                    channel,
                    "subscribe",
                    auth=connection.auth,
                    credential=connection.credential,
                )
            except (PermissionError, HTTPException) as exc:
                reason = exc.detail if isinstance(exc, HTTPException) else str(exc)
                await self.leave(connection, channel)
                revoked += 1
                self.stats.bump("channels_revoked")
                with contextlib.suppress(Exception):
                    await connection.peer.send(
                        {"type": "channel_closed", "channel": channel, "reason": str(reason)}
                    )
        return revoked

    async def _demote(self, connection: Connection) -> None:
        """A token ran out: the connection carries on as an anonymous caller, losing what only the person could use."""
        who = anonymous()
        if connection.held_identity:
            held, connection.held_identity = connection.held_identity, None
            await self._give(self._identity_quota, "identity", held)
        connection.auth, connection.user_id, connection.token_exp = who.auth, None, None
        connection.token = None
        connection.peer.identity = None
        with contextlib.suppress(Exception):
            await connection.peer.send({"type": "token_expired"})
        await self.revalidate(connection)
        self.live.refresh(connection)

    # ── inspection ───────────────────────────────────────────────────────

    def channels(self) -> list[dict[str, Any]]:
        """Channels with subscribers now, and channels that carried traffic here recently even if no one is listening."""
        result: dict[str, dict[str, Any]] = {}
        for room in self.hub.rooms():
            result[room] = {
                "channel": room,
                "subscribers": self.hub.count(room),
                "presence": self.presence.count(room),
                **self.stats.for_channel(room),
            }
        for channel, counters in self.stats.channels.items():
            if channel in result:
                continue
            result[channel] = {
                "channel": channel,
                "subscribers": 0,
                "presence": 0,
                **counters,
            }
        return sorted(result.values(), key=lambda item: item["channel"])

    def channel_stats(self, channel: str) -> dict[str, Any]:
        """This instance's counters for one channel, whether or not anyone is subscribed to it now."""
        return self.stats.for_channel(channel)

    async def remove_subscriber(
        self, channel: str, connection_id: str, reason: str
    ) -> bool:
        """Take one connection off one channel, telling it why with the ``channel_closed`` message clients already handle."""
        connection = self.connections.get(connection_id)
        if connection is None or channel not in connection.channels:
            return False
        await self.leave(connection, channel)
        with contextlib.suppress(Exception):
            await connection.peer.send(
                {"type": "channel_closed", "channel": channel, "reason": reason}
            )
        return True

    async def close_channel(self, channel: str, reason: str) -> int:
        """Take every connection on this instance off *channel*. Returns how many were removed."""
        removed = 0
        for connection in list(self.connections.values()):
            if await self.remove_subscriber(channel, connection.id, reason):
                removed += 1
        return removed

    def forget_rules(self) -> None:
        """Drop the cached channel rules here and in every other server process."""
        self.drop_cached()
        self.cluster.announce("realtime.rules.forget")

    def drop_cached(self) -> None:
        """Forget here what the other services told us."""
        self.platform.forget()
        self.store.invalidate()

    def summary(self) -> dict[str, Any]:
        return {
            "instance": self.instance,
            "instances": self.presence.instances(),
            "uptime_seconds": self.stats.uptime(),
            "draining": self._draining,
            "connections": len(self.connections),
            "channels": len(self.hub.rooms()),
            "subscriptions": self.hub.count(),
            "fanout": self.emitter.transport.__class__.__name__,
            "forward_queue": self.forwarder.pending,
            "live_queries": len(self.live.queries),
            "live_query_updates": self.live.updates,
            "rules_cached": self.store.known(),
            "rules_refreshes": self.store.refreshes,
            "rules_stale_served": self.store.stale_served,
            **self.stats.counts,
        }
