"""API versions served beside the live one, and the previews that expire."""

from __future__ import annotations

from tortoise import fields

from nesto.platform.fields import AnyJSONField, Stamped


class ReleasedVersion(Stamped):
    """The definitions of another environment, frozen and served at ``/rest/<name>`` against this environment's tables.

    ``v1`` is always the live definitions and has no row. A version can later be retired, and its name is then never reused.
    """

    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=16)
    #: The environment the definitions were taken from.
    source_env = fields.CharField(max_length=63)
    #: ``{"definitions": {kind: [row]}, "secrets": {kind: {name: sealed}}}``.
    snapshot = AnyJSONField(default=dict)
    #: ``active`` or ``retired``.
    status = fields.CharField(max_length=16, default="active")
    notes = fields.TextField(default="")
    created_by = fields.CharField(max_length=255, null=True)
    retired_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_released_versions"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class Preview(Stamped):
    """An environment made from another to be tried out, removed when it expires. The environment itself is kessi's."""

    env = fields.CharField(max_length=63, unique=True)
    source = fields.CharField(max_length=63, db_index=True)
    expires_at = fields.DatetimeField(db_index=True)

    class Meta:
        table = "pb_previews"
