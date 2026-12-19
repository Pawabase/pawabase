"""Messages that survive a restart, the latest state of state-sync channels, and devices registered for push.

None of this is in the path of an ordinary publish or subscribe: that stays in memory and Redis.
"""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pingr.platform.fields import AnyJSONField, ulid_pk


class RealtimeMessage(Model):
    """One stored message, for a channel whose rule has ``kind="durable"``. Other channels' history stays in the in-memory backlog."""

    id = ulid_pk()
    env = fields.CharField(max_length=63)
    channel = fields.CharField(max_length=200, db_index=True)
    event = fields.CharField(max_length=120)
    data = AnyJSONField(default=dict)
    #: The publisher's own idempotency key, if it sent one: a retried publish with the same id is kept once.
    client_msg_id = fields.CharField(max_length=128, null=True)
    seq = fields.BigIntField()
    sender = fields.CharField(max_length=128, null=True)
    expires_at = fields.DatetimeField(null=True, db_index=True)

    class Meta:
        table = "pb_realtime_messages"
        unique_together = (("env", "channel", "client_msg_id"),)
        ordering = ["seq"]

    def describe(self) -> dict[str, object]:
        return {
            "id": self.id,
            "channel": self.channel,
            "event": self.event,
            "data": self.data,
            "client_msg_id": self.client_msg_id,
            "seq": self.seq,
            "sender": self.sender,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class RealtimeChannelState(Model):
    """The latest snapshot of a state-sync channel: one row per channel, replaced and never appended."""

    id = ulid_pk()
    env = fields.CharField(max_length=63)
    channel = fields.CharField(max_length=200)
    version = fields.BigIntField(default=0)
    snapshot = AnyJSONField(default=dict)

    class Meta:
        table = "pb_realtime_channel_states"
        unique_together = (("env", "channel"),)

    def describe(self) -> dict[str, object]:
        return {"channel": self.channel, "version": self.version, "snapshot": self.snapshot}


class PushDevice(Model):
    """One device registered for push delivery."""

    id = ulid_pk()
    env = fields.CharField(max_length=63)
    user_id = fields.CharField(max_length=64, null=True, db_index=True)
    #: web | ios | android
    platform = fields.CharField(max_length=16)
    #: The provider's own device handle: a Web Push subscription (endpoint + keys, JSON) or a bare APNs/FCM token.
    token = AnyJSONField()
    last_seen_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "pb_realtime_push_devices"
        unique_together = (("env", "platform", "user_id"),)

    def describe(self) -> dict[str, object]:
        return {
            "id": self.id,
            "user_id": self.user_id,
            "platform": self.platform,
            "last_seen_at": self.last_seen_at.isoformat() if self.last_seen_at else None,
        }
