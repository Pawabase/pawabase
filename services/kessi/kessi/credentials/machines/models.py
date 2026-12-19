"""Machine identities: services and AI agents, and their keys."""

from __future__ import annotations

from tortoise import fields

from kessi.platform.fields import AnyJSONField, Stamped


class Machine(Stamped):
    """A non-human caller: a ``service`` (a job, a backend, a CI pipeline) or an ``agent`` (an AI agent acting on its own or for a team).

    A machine has no password, no email and no sign-in. It holds roles and permissions of its own, optionally belongs to an organization, and
    authenticates with :class:`MachineKey` credentials. Tokens issued for it carry ``actor.type = "machine"`` so policies, logs and audit
    can tell it from a person.
    """

    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=120)
    kind = fields.CharField(max_length=16, default="service")
    description = fields.CharField(max_length=500, default="")
    roles = AnyJSONField(default=list)
    permissions = AnyJSONField(default=list)
    org = fields.CharField(max_length=63, null=True)
    app_metadata = AnyJSONField(default=dict)
    created_by = fields.CharField(max_length=120, default="admin")
    disabled_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_machines"
        unique_together = (("env", "name"),)
        ordering = ["-id"]


class MachineKey(Stamped):
    """A secret a machine signs in with (``pbm_…``). Only a SHA-256 hash is kept; the plaintext is shown once."""

    machine = fields.ForeignKeyField(
        "models.Machine", related_name="keys", on_delete=fields.CASCADE
    )
    name = fields.CharField(max_length=120, default="")
    prefix = fields.CharField(max_length=24)
    key_hash = fields.CharField(max_length=128, unique=True, db_index=True)
    scopes = AnyJSONField(default=list)
    expires_at = fields.DatetimeField(null=True)
    last_used_at = fields.DatetimeField(null=True)
    last_ip = fields.CharField(max_length=64, null=True)
    use_count = fields.IntField(default=0)
    revoked_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_machine_keys"
        ordering = ["-id"]
