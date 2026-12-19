from __future__ import annotations

from tortoise import fields

from nesto.platform.fields import Stamped


class Domain(Stamped):
    """A hostname an environment answers on, once the owner has shown they control it."""

    env = fields.CharField(max_length=63, db_index=True)
    hostname = fields.CharField(max_length=253, unique=True)
    token = fields.CharField(max_length=64)
    #: ``pending``, ``verified`` or ``failed``.
    status = fields.CharField(max_length=12, default="pending")
    verified_at = fields.DatetimeField(null=True)
    last_checked_at = fields.DatetimeField(null=True)
    last_error = fields.TextField(null=True)

    class Meta:
        table = "pb_domains"
        ordering = ["hostname"]
