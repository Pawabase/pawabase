"""Metered usage."""

from __future__ import annotations

from tortoise import fields

from storage_api.platform.fields import Stamped


class UsageCounter(Stamped):
    """A gauge (``period`` empty), here the project's stored bytes. Made by the first write; changed only by atomic increments."""

    project_id = fields.CharField(max_length=64)
    metric = fields.CharField(max_length=48)
    period = fields.CharField(max_length=7, default="")
    value = fields.BigIntField(default=0)

    class Meta:
        table = "pb_usage_counters"
        unique_together = (("project_id", "metric", "period"),)
