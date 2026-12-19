"""Keys people create to call the API as themselves."""

from __future__ import annotations

from tortoise import fields

from kessi.platform.fields import AnyJSONField, Stamped


class UserApiKey(Stamped):
    """A key a person creates to call the API as themselves, without signing in.

    Only a SHA-256 hash is kept; the plaintext is shown once. A key acts with the person's own roles and permissions, narrowed to
    ``scopes`` when it has any, and stops working when the person is disabled or deleted.
    """

    user = fields.ForeignKeyField(
        "models.User", related_name="api_keys", on_delete=fields.CASCADE
    )
    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=120)
    prefix = fields.CharField(max_length=24)
    key_hash = fields.CharField(max_length=128, unique=True, db_index=True)
    scopes = AnyJSONField(default=list)
    org = fields.CharField(max_length=63, null=True)
    expires_at = fields.DatetimeField(null=True)
    last_used_at = fields.DatetimeField(null=True)
    last_ip = fields.CharField(max_length=64, null=True)
    use_count = fields.IntField(default=0)
    revoked_at = fields.DatetimeField(null=True)

    class Meta:
        table = "akz_user_api_keys"
