"""Single-use tokens behind every emailed link, code and challenge."""

from __future__ import annotations

from tortoise import fields

from kessi.platform.fields import AnyJSONField, Stamped


class OneTimeToken(Stamped):
    """A single-use token for verification, recovery, magic links, invitations and MFA challenges.

    The token itself is signed with Sillo's ``URLSafeTimedSerializer`` and
    carries this row's id; the row makes it single-use.
    """

    env = fields.CharField(max_length=63)
    purpose = fields.CharField(max_length=32)
    user = fields.ForeignKeyField(
        "models.User", related_name="tokens", null=True, on_delete=fields.CASCADE
    )
    email = fields.CharField(max_length=255, null=True)
    data = AnyJSONField(default=dict)
    expires_at = fields.DatetimeField()
    used_at = fields.DatetimeField(null=True)

    class Meta:
        table = "akz_one_time_tokens"
