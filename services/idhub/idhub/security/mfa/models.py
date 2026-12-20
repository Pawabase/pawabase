"""Second factors and backup codes."""

from __future__ import annotations

from tortoise import fields

from idhub.platform.fields import Stamped


class MfaFactor(Stamped):
    """A second factor. TOTP secrets are encrypted at rest."""

    user = fields.ForeignKeyField(
        "models.User", related_name="factors", on_delete=fields.CASCADE
    )
    kind = fields.CharField(max_length=16, default="totp")
    secret_ciphertext = fields.TextField()
    confirmed_at = fields.DatetimeField(null=True)
    last_used_step = fields.BigIntField(default=0)
    friendly_name = fields.CharField(max_length=100, default="Authenticator app")

    class Meta:
        table = "akz_mfa_factors"


class RecoveryCode(Stamped):
    """A single-use MFA recovery code, stored as a SHA-256 hash."""

    user = fields.ForeignKeyField(
        "models.User", related_name="recovery_codes", on_delete=fields.CASCADE
    )
    code_hash = fields.CharField(max_length=128, db_index=True)
    used_at = fields.DatetimeField(null=True)

    class Meta:
        table = "akz_recovery_codes"
