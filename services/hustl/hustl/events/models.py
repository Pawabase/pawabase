"""Events and what they are connected to."""

from __future__ import annotations

from tortoise import fields

from hustl.definitions.models import Definition
from hustl.platform.fields import AnyJSONField, Stamped


class EventSubscription(Definition):
    """Connects events to consumers.

    Attributes:
        event: Name or pattern (``order.*``).
        target_type: ``flow``, ``realtime`` (publish to a channel)
            or ``webhook`` (deliver to subscribed endpoints).
        target: The flow name, or the channel template.
        condition: Optional condition on ``event`` (``{"eq": ["$event.payload.status", "paid"]}``).
    """

    event = fields.CharField(max_length=128)
    target_type = fields.CharField(max_length=16)
    target = fields.CharField(max_length=255, default="")
    condition = AnyJSONField(null=True)
    enabled = fields.BooleanField(default=True)

    class Meta:
        table = "pb_event_subscriptions"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class EventLog(Stamped):
    """A published event and what consumed it."""

    event_id = fields.CharField(max_length=64, unique=True, db_index=True)
    env = fields.CharField(max_length=63)
    name = fields.CharField(max_length=128, db_index=True)
    source = fields.CharField(max_length=32)
    actor = fields.CharField(max_length=255, null=True)
    payload = AnyJSONField(null=True)
    request_id = fields.CharField(max_length=64, null=True)
    occurred_at = fields.CharField(max_length=40)
    consumers = AnyJSONField(default=list)
    #: Set once every consumer has been handed its work. A row without it is resumed by a retry, skipping consumers already served.
    routed_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_event_log"
        ordering = ["-id"]
