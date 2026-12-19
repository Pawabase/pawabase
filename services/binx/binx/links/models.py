"""Share links."""

from __future__ import annotations

from tortoise import fields

from binx.platform.fields import Stamped


class ObjectShare(Stamped):
    """A temporary link to one object of one bucket of one environment, and nothing else.

    Lookup is by the token's SHA-256; the token itself is kept only sealed, for Studio's copy button. ``permissions`` is ``view``,
    ``download`` or ``both``.
    """

    env = fields.CharField(max_length=63, db_index=True)
    bucket = fields.CharField(max_length=63)
    key = fields.CharField(max_length=1024)
    token_hash = fields.CharField(max_length=64, unique=True)
    token_ciphertext = fields.TextField(default="")
    permissions = fields.CharField(max_length=12, default="both")
    label = fields.CharField(max_length=120, default="")
    expires_at = fields.DatetimeField()
    revoked_at = fields.DatetimeField(null=True)
    created_by = fields.CharField(max_length=120, default="")
    hits = fields.IntField(default=0)
    last_used_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_object_shares"
        ordering = ["-created_at"]
