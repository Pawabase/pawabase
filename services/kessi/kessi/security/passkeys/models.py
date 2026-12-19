"""Passkeys (WebAuthn credentials)."""

from __future__ import annotations

from tortoise import fields

from kessi.platform.fields import AnyJSONField, Stamped


class Passkey(Stamped):
    """A passkey: a public key the person's device holds the private half of (WebAuthn).

    The credential id and public key are stored base64url-encoded. ``sign_count`` rises with every use, so a cloned authenticator
    shows up as a count that fails to move forward.
    """

    user = fields.ForeignKeyField(
        "models.User", related_name="passkeys", on_delete=fields.CASCADE
    )
    env = fields.CharField(max_length=63)
    credential_id = fields.CharField(max_length=1024)
    public_key = fields.TextField()
    sign_count = fields.BigIntField(default=0)
    transports = AnyJSONField(default=list)
    #: ``single_device`` or ``multi_device`` (synced between a person's devices), and whether the credential is backed up.
    device_type = fields.CharField(max_length=16, default="single_device")
    backed_up = fields.BooleanField(default=False)
    name = fields.CharField(max_length=100, default="Passkey")
    last_used_at = fields.DatetimeField(null=True)

    class Meta:
        table = "akz_passkeys"
        unique_together = (("env", "credential_id"),)
