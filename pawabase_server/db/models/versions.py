"""A published API version served next to the live one, over the same tables."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField


class ReleasedVersion(Model):
    """The definitions of another environment, frozen and served at ``/rest/<name>`` against this environment's tables.

    ``v1`` is always the live definitions and has no row. A version is added by releasing an environment's definitions as a name such as
    ``v2``; it can later be retired, and its name is then never reused.
    """

    id = ulid_pk()
    environment = fields.ForeignKeyField(
        "models.Environment", related_name="released_versions", on_delete=fields.CASCADE
    )
    name = fields.CharField(max_length=16)
    #: The environment the definitions were taken from.
    source_env = fields.CharField(max_length=63)
    #: The frozen definitions (the shape ``snapshot_environment`` returns).
    snapshot = AnyJSONField(default=dict)
    #: ``active`` or ``retired``.
    status = fields.CharField(max_length=16, default="active")
    notes = fields.TextField(default="")
    created_by = fields.CharField(max_length=255, null=True)
    retired_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_released_versions"
        unique_together = (("environment", "name"),)
        ordering = ["name"]
