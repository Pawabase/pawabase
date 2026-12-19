"""People and the identities, passwords and history attached to them.

Table names are the old server's (``akz_*``), so a project's identity data moves across with a plain copy.
"""

from __future__ import annotations

from tortoise import fields

from kessi.platform.fields import AnyJSONField, Stamped


class User(Stamped):
    """An environment's user. Email and username are unique per environment."""

    env = fields.CharField(max_length=63, db_index=True)
    email = fields.CharField(max_length=255, db_index=True)
    username = fields.CharField(max_length=150, db_index=True)
    name = fields.CharField(max_length=200, default="")
    avatar_url = fields.CharField(max_length=2048, null=True)
    phone = fields.CharField(max_length=32, null=True)
    password = fields.CharField(max_length=256, default="")
    #: Profile data the person may edit (rides in tokens as ``meta``; never trusted by policies).
    user_metadata = AnyJSONField(default=dict)
    #: Data only the application (secret keys, Studio) may edit (rides in tokens as ``app``).
    app_metadata = AnyJSONField(default=dict)
    is_active = fields.BooleanField(default=True)
    is_staff = fields.BooleanField(default=False)
    is_superuser = fields.BooleanField(default=False)
    email_verified_at = fields.DatetimeField(null=True)
    disabled_at = fields.DatetimeField(null=True)
    failed_logins = fields.IntField(default=0)
    locked_until = fields.DatetimeField(null=True)
    mfa_enabled = fields.BooleanField(default=False)
    password_changed_at = fields.DatetimeField(null=True)
    last_login = fields.DatetimeField(null=True)
    last_sign_in_ip = fields.CharField(max_length=64, null=True)

    class Meta:
        table = "akz_users"
        unique_together = (("env", "email"), ("env", "username"))

    @property
    def is_disabled(self) -> bool:
        return self.disabled_at is not None or not self.is_active


class Identity(Stamped):
    """An external identity (a social provider, or a company's SSO) linked to a user."""

    user = fields.ForeignKeyField("models.User", related_name="identities", on_delete=fields.CASCADE)
    env = fields.CharField(max_length=63)
    provider = fields.CharField(max_length=64)
    subject = fields.CharField(max_length=255)
    email = fields.CharField(max_length=255, null=True)
    email_verified = fields.BooleanField(default=False)
    data = AnyJSONField(default=dict)
    last_sign_in_at = fields.DatetimeField(null=True)

    class Meta:
        table = "akz_identities"
        unique_together = (("env", "provider", "subject"),)


class PasswordHistory(Stamped):
    """Previous password hashes, so the directory can refuse reusing the last few."""

    user = fields.ForeignKeyField("models.User", related_name="password_history", on_delete=fields.CASCADE)
    env = fields.CharField(max_length=63)
    password_hash = fields.CharField(max_length=256)

    class Meta:
        table = "akz_password_history"
        ordering = ["-id"]


class LoginEvent(Stamped):
    """Authentication history: sign-ins, failures, refreshes, sign-outs, resets, profile changes."""

    env = fields.CharField(max_length=63, db_index=True)
    user_id = fields.CharField(max_length=26, null=True, db_index=True)
    email = fields.CharField(max_length=255, null=True)
    kind = fields.CharField(max_length=32)
    method = fields.CharField(max_length=32, default="password")
    success = fields.BooleanField(default=True)
    reason = fields.CharField(max_length=255, null=True)
    ip = fields.CharField(max_length=64, null=True)
    user_agent = fields.CharField(max_length=512, null=True)

    class Meta:
        table = "akz_login_events"
        ordering = ["-id"]
