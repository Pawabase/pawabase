"""What people and services did: the audit log of management changes, and the events that went by."""

from __future__ import annotations

from tortoise import fields

from nesto.platform.fields import AnyJSONField, Stamped


class AuditEntry(Stamped):
    """What changed on the management plane."""

    env = fields.CharField(max_length=63, null=True, db_index=True)
    actor = fields.CharField(max_length=255, null=True)
    action = fields.CharField(max_length=100)
    target = fields.CharField(max_length=255, default="")
    details = AnyJSONField(default=dict)
    #: The event that brought it, so reading an event twice never writes it twice.
    event_id = fields.CharField(max_length=64, null=True, unique=True)

    class Meta:
        table = "pb_audit"
        ordering = ["-id"]


class ActivityEvent(Stamped):
    """That an event was published, without its payload: what the event counts are made from. hustl keeps the events themselves."""

    event_id = fields.CharField(max_length=64, unique=True)
    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=200)
    source = fields.CharField(max_length=32)
    actor = fields.CharField(max_length=255, null=True)
    occurred_at = fields.DatetimeField(db_index=True)

    class Meta:
        table = "pb_activity"
        ordering = ["-id"]
