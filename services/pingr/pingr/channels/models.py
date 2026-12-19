"""Channel rules as records Studio can list, create and edit."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pingr.platform.fields import ulid_pk


class RealtimeChannelConfig(Model):
    """One channel rule: the stored sibling of the hand-edited ``settings["realtime"]["channels"]`` list and of the automatic rules
    for realtime resources. ``Environments.realtime_settings`` merges all three."""

    id = ulid_pk()
    env = fields.CharField(max_length=63)
    #: May use ``*`` and ``{{ auth.* }}`` templates, exactly like a JSON-configured rule (see ``channels/rules.py``).
    pattern = fields.CharField(max_length=200)
    #: public | private | presence | protected | ephemeral | durable. Only ``durable`` changes behaviour: its publishes are stored.
    kind = fields.CharField(max_length=16, default="public")
    subscribe = fields.CharField(max_length=64, default="authenticated")
    publish = fields.CharField(max_length=64, default="authenticated")
    presence = fields.BooleanField(default=True)
    history = fields.IntField(default=50)
    #: 0 keeps the installation default (``Settings.max_payload_bytes``).
    message_size_limit = fields.IntField(default=0)
    #: Publishes per second per connection on this channel, 0 for no extra limit beyond the connection's own.
    publish_rate_limit = fields.IntField(default=0)
    #: Subscribers a channel of this pattern may have at once, 0 for unlimited.
    subscription_limit = fields.IntField(default=0)
    #: Seconds a durable channel's messages are kept; 0 keeps the installation default.
    retention_seconds = fields.IntField(default=0)
    description = fields.CharField(max_length=300, default="")

    class Meta:
        table = "pb_realtime_channel_configs"
        unique_together = (("env", "pattern"),)
        ordering = ["pattern"]

    def describe(self) -> dict[str, object]:
        return {
            "id": self.id,
            "pattern": self.pattern,
            "kind": self.kind,
            "subscribe": self.subscribe,
            "publish": self.publish,
            "presence": self.presence,
            "history": self.history,
            "message_size_limit": self.message_size_limit,
            "publish_rate_limit": self.publish_rate_limit,
            "subscription_limit": self.subscription_limit,
            "retention_seconds": self.retention_seconds,
            "description": self.description,
        }
