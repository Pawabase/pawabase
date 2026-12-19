"""Each request the instance served, and the per-minute counters made from them."""

from __future__ import annotations

from tortoise import fields

from nesto.platform.fields import AnyJSONField, Stamped


class RequestLog(Stamped):
    """One request to an environment and its structured trace notes."""

    request_id = fields.CharField(max_length=64, db_index=True)
    service = fields.CharField(max_length=32, db_index=True)
    env = fields.CharField(max_length=63, db_index=True)
    method = fields.CharField(max_length=16)
    path = fields.TextField()
    route = fields.CharField(max_length=512, null=True)
    status = fields.IntField(db_index=True)
    duration_ms = fields.FloatField(default=0)
    started_at = fields.CharField(max_length=40, db_index=True)
    role = fields.CharField(max_length=64, null=True)
    user = fields.CharField(max_length=255, null=True)
    ip = fields.CharField(max_length=64, null=True)
    #: ISO 3166-1 alpha-2 code of the caller's country (empty when it could not be told: a private address, or no source set up).
    country = fields.CharField(max_length=2, null=True)
    user_agent = fields.TextField(null=True)
    error = fields.TextField(null=True)
    notes = AnyJSONField(default=dict)
    #: Bytes of request body received and of response body sent (empty on rows written before these were counted).
    bytes_in = fields.BigIntField(null=True)
    bytes_out = fields.BigIntField(null=True)

    class Meta:
        table = "pb_request_logs"
        ordering = ["-id"]


class MetricCounter(Stamped):
    """A per-minute counter written by ``metric.increment`` and platform code."""

    env = fields.CharField(max_length=63)
    name = fields.CharField(max_length=128, db_index=True)
    tags = fields.CharField(max_length=512, default="")
    window = fields.DatetimeField(db_index=True)
    value = fields.FloatField(default=0)
    count = fields.IntField(default=0)

    class Meta:
        table = "pb_metrics"
        unique_together = (("env", "name", "tags", "window"),)
        ordering = ["-window"]
