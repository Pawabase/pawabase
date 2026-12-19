"""The Ed25519 keys every token is signed with."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields


class SigningKey(Model):
    """The newest active key signs; every key not yet retired stays in the JWKS so tokens it signed still verify."""

    kid = fields.CharField(max_length=32, primary_key=True)
    #: The private key as PEM, sealed with a key derived from the instance secret.
    private_key = fields.TextField()
    public_jwk = fields.JSONField()
    active = fields.BooleanField(default=True)
    retired_at = fields.DatetimeField(null=True)
    created_at = fields.DatetimeField(auto_now_add=True)

    class Meta:
        table = "kessi_signing_keys"
