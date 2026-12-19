"""Alarm rules and what became of them."""

from __future__ import annotations

from tortoise import fields

from nesto.platform.fields import AnyJSONField, Stamped


class AlarmRule(Stamped):
    """A watch on one metric of an environment: when it crosses a line for long enough, people are told."""

    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=120)
    description = fields.TextField(default="")
    metric = fields.CharField(max_length=64)
    #: ``gt``, ``gte``, ``lt`` or ``lte``.
    comparison = fields.CharField(max_length=4, default="gt")
    threshold = fields.FloatField(default=0)
    window_minutes = fields.IntField(default=5)
    #: Checks in a row that must breach before the alarm fires, so a blip does not page anyone.
    breaches_needed = fields.IntField(default=1)
    recipients = AnyJSONField(default=list)
    enabled = fields.BooleanField(default=True)
    #: ``ok``, ``alarm`` or ``unknown`` (never checked, or no data).
    state = fields.CharField(max_length=16, default="unknown")
    state_since = fields.DatetimeField(null=True)
    last_value = fields.FloatField(null=True)
    last_checked_at = fields.DatetimeField(null=True)
    breach_count = fields.IntField(default=0)
    last_notified_at = fields.DatetimeField(null=True)
    #: While in alarm, tell people again after this many minutes. 0 tells them once.
    renotify_minutes = fields.IntField(default=0)
    muted_until = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_alarm_rules"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class AlarmEvent(Stamped):
    """One change of an alarm's state, and whether anyone was told."""

    rule = fields.ForeignKeyField(
        "models.AlarmRule", related_name="events", on_delete=fields.CASCADE
    )
    env = fields.CharField(max_length=63, db_index=True)
    from_state = fields.CharField(max_length=16)
    to_state = fields.CharField(max_length=16)
    value = fields.FloatField(null=True)
    message = fields.TextField(default="")
    notified = fields.BooleanField(default=False)
    error = fields.TextField(null=True)

    class Meta:
        table = "pb_alarm_events"
        ordering = ["-id"]
