"""How an agent reaches another service."""

from __future__ import annotations

from tortoise import fields

from mindr.platform.definition import _Definition
from mindr.platform.fields import AnyJSONField


class Connection(_Definition):
    """How an agent reaches another service. It names a secret rather than holding one, so promoting it never copies a key."""

    env = fields.CharField(max_length=63, db_index=True)
    #: ``web_search``, ``notion`` or ``mcp``.
    kind = fields.CharField(max_length=32)
    #: For ``web_search``: ``provider``. For ``mcp``: ``url`` and ``header`` (default ``Authorization``).
    config = AnyJSONField(default=dict)
    #: The environment secret holding its key. Empty when it needs none.
    secret = fields.CharField(max_length=128, default="")
    enabled = fields.BooleanField(default=True)

    class Meta:
        table = "pb_connections"
        unique_together = (("env", "name"),)
        ordering = ["name"]
