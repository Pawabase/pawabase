"""What the project has used: the month's message count, and the hourly rollup billing reads."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pingr.platform.fields import ulid_pk


class UsageCounter(Model):
    """A metered count for one month (``period`` is ``YYYY-MM``). ``value`` is changed only by atomic increments."""

    id = ulid_pk()
    metric = fields.CharField(max_length=48)
    period = fields.CharField(max_length=7, default="")
    value = fields.BigIntField(default=0)

    class Meta:
        table = "pb_usage_counters"
        unique_together = (("metric", "period"),)


class RealtimeUsageRecord(Model):
    """One usage rollup per environment per hour: the billing-grade record, since live counters reset on restart."""

    id = ulid_pk()
    env = fields.CharField(max_length=63)
    #: The start of the hour this row covers, always UTC, always on the hour.
    hour = fields.DatetimeField(db_index=True)
    peak_connections = fields.IntField(default=0)
    connection_minutes = fields.FloatField(default=0)
    messages_published = fields.BigIntField(default=0)
    messages_delivered = fields.BigIntField(default=0)
    bytes_in = fields.BigIntField(default=0)
    bytes_out = fields.BigIntField(default=0)

    class Meta:
        table = "pb_realtime_usage_records"
        unique_together = (("env", "hour"),)
        ordering = ["-hour"]

    def describe(self) -> dict[str, object]:
        return {
            "hour": self.hour.isoformat() if self.hour else None,
            "peak_connections": self.peak_connections,
            "connection_minutes": self.connection_minutes,
            "messages_published": self.messages_published,
            "messages_delivered": self.messages_delivered,
            "bytes_in": self.bytes_in,
            "bytes_out": self.bytes_out,
        }
