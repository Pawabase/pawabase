"""An integration installed in an environment: Pawabase's own record of it, not a definition the owner edits."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField


class Integration(Model):
    """One integration (``bachs``) in one environment.

    The logic of an integration is Pawabase's own code, so nothing here is a flow, route or hook the owner can open and change. What the
    owner may shape is ``config``: limits and rules the integration's code reads. ``credentials`` is the provider's key and signing secret,
    sealed with the installation's key and never shown again. ``state`` is what Pawabase keeps while running it (counters).
    """

    id = ulid_pk()
    environment = fields.ForeignKeyField(
        "models.Environment", related_name="integrations", on_delete=fields.CASCADE
    )
    key = fields.CharField(max_length=40)
    version = fields.IntField(default=1)
    config = AnyJSONField(default=dict)
    credentials = fields.TextField(null=True)
    state = AnyJSONField(default=dict)

    class Meta:
        table = "pb_integrations"
        unique_together = (("environment", "key"),)
