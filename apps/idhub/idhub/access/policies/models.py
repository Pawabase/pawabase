"""Named policies: reusable conditions that tables, buckets, channels, routes and flows refer to."""

from __future__ import annotations

from tortoise import fields

from idhub.platform.fields import AnyJSONField, Stamped


class PolicyDef(Stamped):
    name = fields.CharField(max_length=128, unique=True)
    description = fields.TextField(default="")
    condition = AnyJSONField(default=dict)

    class Meta:
        table = "pb_policies"
        schema = "meta"
        ordering = ["name"]
