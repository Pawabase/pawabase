"""Custom API routes."""

from __future__ import annotations

from tortoise import fields

from hustl.definitions.models import Definition
from hustl.platform.fields import AnyJSONField


class RouteDef(Definition):
    """A custom API route served by a flow."""

    method = fields.CharField(max_length=10, default="POST")
    path = fields.CharField(max_length=255)
    policy = AnyJSONField(null=True)
    input_fields = AnyJSONField(null=True)
    input_schema = fields.CharField(max_length=128, null=True)
    response_schema = fields.CharField(max_length=128, null=True)
    transformer = AnyJSONField(null=True)
    handler_type = fields.CharField(max_length=16, default="flow")
    handler = fields.CharField(max_length=128)
    rate_limit = AnyJSONField(default=dict)
    cache_ttl = fields.IntField(default=0)
    tags = AnyJSONField(default=list)
    enabled = fields.BooleanField(default=True)

    class Meta:
        table = "pb_routes"
        unique_together = (("env", "method", "path"),)
        ordering = ["path"]
