"""Work kept in mindr's own database until it is done."""

from __future__ import annotations

from tortoise import fields

from mindr.platform.fields import AnyJSONField, Stamped


class UsageCounter(Stamped):
    """How many of a monthly allowance an environment has used (builder messages)."""

    env = fields.CharField(max_length=63, db_index=True)
    metric = fields.CharField(max_length=64)
    period = fields.CharField(max_length=7)
    value = fields.IntField(default=0)

    class Meta:
        table = "pb_mindr_usage"
        unique_together = (("env", "metric", "period"),)


class Job(Stamped):
    """One piece of background work. A row is claimed by one worker at a time and kept a day after it ends."""

    env = fields.CharField(max_length=63, db_index=True)
    kind = fields.CharField(max_length=48)
    target = fields.CharField(max_length=200, default="")
    payload = AnyJSONField(default=dict)
    #: ``queued``, ``active``, ``done`` or ``failed``.
    status = fields.CharField(max_length=10, default="queued")
    attempts = fields.IntField(default=0)
    run_at = fields.DatetimeField()
    #: When a worker holding it counts as dead.
    locked_until = fields.DatetimeField(null=True)
    error = fields.TextField(default="")

    class Meta:
        table = "pb_mindr_jobs"
        indexes = (("status", "run_at"),)
