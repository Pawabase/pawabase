"""The builder's conversations: what was asked, what it changed, and what is waiting for a yes."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField


class BuilderSession(Model):
    """One conversation with the builder in one environment."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    title = fields.CharField(max_length=200, default="")
    #: ``ask`` (each change waits for a yes), ``auto`` (changes are made as it goes) or ``plan`` (it only reads and proposes).
    mode = fields.CharField(max_length=8, default="ask")
    #: ``idle``, ``running``, ``waiting`` (changes to approve) or ``failed``.
    status = fields.CharField(max_length=10, default="idle")
    #: pydantic_ai's message history, to carry the conversation on.
    messages = AnyJSONField(default=list)
    #: What the person sees, in order: their messages, its replies, and each change proposed, made, declined or undone.
    events = AnyJSONField(default=list)
    #: Changes made, with the definition before and after, for review and undo.
    changes = AnyJSONField(default=list)
    #: Batches of changes waiting for a decision: ``[{id, summary, changes}]``.
    pending = AnyJSONField(default=list)
    error = fields.TextField(default="")
    #: The allowance the latest message was counted against (``plan`` or ``extra``) until its run ends well; a run that fails
    #: gives it back. ``None`` when nothing is owed (no limit, already settled, or given back).
    charged = fields.CharField(max_length=8, null=True)
    actor = fields.CharField(max_length=200, default="")
    input_tokens = fields.IntField(default=0)
    output_tokens = fields.IntField(default=0)

    class Meta:
        table = "pb_builder_sessions"
        ordering = ["-updated_at"]
        indexes = (("env", "updated_at"),)
