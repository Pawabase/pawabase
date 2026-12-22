from __future__ import annotations

from tortoise import fields

from control.platform.fields import Stamped


class Secret(Stamped):
    """An encrypted configuration value. The management API never returns its plaintext."""

    name = fields.CharField(max_length=128, unique=True)
    ciphertext = fields.TextField()
    description = fields.TextField(default="")
    updated_by = fields.CharField(max_length=255, null=True)
    #: The value this one replaced, kept so a bad rotation can be undone.
    previous_ciphertext = fields.TextField(null=True)
    version = fields.IntField(default=1)
    rotated_at = fields.DatetimeField(null=True)
    #: A reminder, not a job: a secret older than this is shown as due for rotation.
    rotate_every_days = fields.IntField(null=True)

    class Meta:
        table = "pb_secrets"
        ordering = ["name"]
