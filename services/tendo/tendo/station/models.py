"""Instructions the control plane asked this agent to carry out, kept so a repeat is answered, not done twice."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from tendo.platform.fields import AnyJSONField


class AgentOperation(Model):
    """One operation a runtime agent was asked to perform.

    ``id`` is the control plane's operation id (its idempotency key). ``result`` is what was reported back.
    """

    id = fields.CharField(max_length=64, primary_key=True)
    kind = fields.CharField(max_length=48)
    project_id = fields.CharField(max_length=64, null=True, db_index=True)
    status = fields.CharField(max_length=16, default="running")
    attempts = fields.IntField(default=1)
    nonce = fields.CharField(max_length=64, null=True)
    result = AnyJSONField(default=dict)
    error = fields.CharField(max_length=500, null=True)

    class Meta:
        table = "pb_agent_operations"
