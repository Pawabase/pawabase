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


class PawaTask(Model):
    """Instructions Pawa carries out on its own: on a schedule, or as a watched loop that runs round after round until done.

    ``how`` is ``schedule`` (``cron`` or ``every_minutes``) or ``loop`` (every ``every_minutes``, until Pawa says the goal in
    ``until`` is met or ``max_rounds`` have run). ``mode`` is the one its conversations use: in ``ask`` a change to the project's
    definitions waits for a person's yes, in ``auto`` it is made. ``state``: ``idle`` (waiting for its time), ``queued``,
    ``running``, ``paused`` (by a person, or after failing again and again, or with no messages left: ``paused_reason`` says
    which) or ``finished`` (a loop that reached its goal or its last round).
    """

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=80)
    instructions = fields.TextField()
    how = fields.CharField(max_length=8, default="schedule")
    cron = fields.CharField(max_length=120, null=True)
    timezone = fields.CharField(max_length=64, null=True)
    every_minutes = fields.IntField(null=True)
    until = fields.TextField(null=True)
    max_rounds = fields.IntField(default=10)
    rounds_done = fields.IntField(default=0)
    mode = fields.CharField(max_length=8, default="ask")
    enabled = fields.BooleanField(default=True)
    state = fields.CharField(max_length=10, default="idle", db_index=True)
    paused_reason = fields.TextField(default="")
    next_run_at = fields.DatetimeField(null=True, db_index=True)
    last_run_at = fields.DatetimeField(null=True)
    failures_in_row = fields.IntField(default=0)
    actor = fields.CharField(max_length=200, default="")

    class Meta:
        table = "pb_pawa_tasks"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class PawaTaskRun(Model):
    """One run of a task: its round, how it ended, a line on what it did, and the conversation that holds the rest."""

    id = ulid_pk()
    task = fields.ForeignKeyField("models.PawaTask", related_name="runs", on_delete=fields.CASCADE)
    env = fields.CharField(max_length=63, db_index=True)
    round = fields.IntField(default=1)
    #: ``running``, ``done``, ``waiting`` (changes wait for a yes in its conversation), ``failed`` or ``skipped``.
    status = fields.CharField(max_length=10, default="running")
    summary = fields.TextField(default="")
    error = fields.TextField(default="")
    session_id = fields.CharField(max_length=26, null=True)
    started_at = fields.DatetimeField()
    finished_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_pawa_task_runs"
        ordering = ["-id"]
