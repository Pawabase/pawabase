"""Sessions: one token family per signed-in device, and the tokens issued in it."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from kessi.platform.fields import Stamped


class SessionInfo(Model):
    """What is known about one token family: the device, the assurance level, the organization, how it began."""

    family = fields.CharField(max_length=64, primary_key=True)
    user = fields.ForeignKeyField("models.User", related_name="sessions", on_delete=fields.CASCADE)
    env = fields.CharField(max_length=63, db_index=True)
    method = fields.CharField(max_length=32)
    aal = fields.CharField(max_length=8, default="aal1")
    #: The organization (slug) the session's tokens are issued for. Refreshes keep it; naming another switches it.
    org = fields.CharField(max_length=63, null=True)
    ip = fields.CharField(max_length=64, null=True)
    user_agent = fields.CharField(max_length=512, null=True)
    last_refreshed_at = fields.DatetimeField(null=True)
    revoked_at = fields.DatetimeField(null=True)

    class Meta:
        table = "akz_sessions"


class SessionToken(Stamped):
    """An access or refresh token issued in a family. A consumed refresh token coming back revokes the whole family."""

    user_id = fields.CharField(max_length=26, db_index=True)
    family = fields.CharField(max_length=64, db_index=True)
    jti = fields.CharField(max_length=64, unique=True)
    kind = fields.CharField(max_length=8)  # access | refresh
    expires_at = fields.DatetimeField()
    consumed_at = fields.DatetimeField(null=True)
    revoked = fields.BooleanField(default=False)

    class Meta:
        table = "kessi_session_tokens"
