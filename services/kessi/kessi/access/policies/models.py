"""Named policies: reusable conditions that tables, buckets, channels, routes and flows refer to."""

from __future__ import annotations

from tortoise import fields

from kessi.platform.fields import AnyJSONField, Stamped


class PolicyDef(Stamped):
    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=128)
    description = fields.TextField(default="")
    condition = AnyJSONField(default=dict)

    class Meta:
        table = "pb_policies"
        unique_together = (("env", "name"),)
        ordering = ["name"]
