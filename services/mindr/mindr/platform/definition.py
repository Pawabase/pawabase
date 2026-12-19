"""What a definition owned by mindr has: a ULID, a name and a description."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from mindr.platform.fields import ulid_pk


class _Definition(Model):
    id = ulid_pk()
    name = fields.CharField(max_length=128)
    description = fields.TextField(default="")

    class Meta:
        abstract = True
