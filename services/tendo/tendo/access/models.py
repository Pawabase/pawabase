from __future__ import annotations

from tortoise import fields

from tendo.platform.fields import Stamped


class AgentKey(Stamped):
    """A key for ``/agent/v1``, shown once as ``pbag_<id>_<secret>``; only a hash of the secret is stored, so a lost key is replaced."""

    name = fields.CharField(max_length=120)
    secret_hash = fields.CharField(max_length=64)
    #: ``admin`` can change things; ``read`` can only look.
    role = fields.CharField(max_length=16, default="admin")
    last_used_at = fields.DatetimeField(null=True)
    revoked_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_agent_keys"
