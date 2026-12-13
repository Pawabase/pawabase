"""Issues: failures grouped by what went wrong, with a life of their own (resolve, ignore, regress). See ``pawabase_server.issues``."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField

#: ``unresolved`` (needs a look), ``resolved`` (fixed; a new occurrence reopens it as a regression), ``ignored`` (hidden, for a while or
#: for good; a new occurrence after ``ignored_until`` brings it back).
STATUSES = ("unresolved", "resolved", "ignored")


class Issue(Model):
    """One problem: every failure with the same fingerprint (the same kind of error in the same place) in one environment."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    fingerprint = fields.CharField(max_length=40)
    #: Where it comes from: ``api``, ``jobs``, ``flows``, ``webhooks`` or ``mail``.
    service = fields.CharField(max_length=16, db_index=True)
    #: The error's type (``FlowError``, ``HTTP 500``).
    kind = fields.CharField(max_length=200)
    #: What a person reads first: the type and the first line of the message.
    title = fields.CharField(max_length=300)
    #: Where it happened: the route, the flow and its step, the job, the webhook endpoint.
    culprit = fields.CharField(max_length=300, default="")
    #: The latest message in full (the first line is in the title).
    message = fields.TextField(default="")
    status = fields.CharField(max_length=16, default="unresolved", db_index=True)
    first_seen = fields.DatetimeField()
    last_seen = fields.DatetimeField(db_index=True)
    #: Occurrences ever recorded (occurrence rows older than the retention are deleted; the count stays).
    count = fields.BigIntField(default=0)
    #: The newest occurrence's trace reference, to open its whole story.
    last_trace = fields.CharField(max_length=128, null=True)
    resolved_at = fields.DatetimeField(null=True)
    resolved_by = fields.CharField(max_length=255, null=True)
    ignored_until = fields.DatetimeField(null=True)
    regressed_at = fields.DatetimeField(null=True)
    times_regressed = fields.IntField(default=0)
    #: Who is looking at it (an email, as Studio names people).
    assignee = fields.CharField(max_length=255, null=True)
    #: Set when the team was last emailed about it (new, or back after being resolved).
    notified_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_issues"
        unique_together = (("env", "fingerprint"),)
        ordering = ["-last_seen"]


class IssueOccurrence(Model):
    """One failure counted against an issue. ``ref`` names the row it came from, so reading the same failure twice never counts twice."""

    id = ulid_pk()
    issue = fields.ForeignKeyField("models.Issue", related_name="occurrences", on_delete=fields.CASCADE)
    env = fields.CharField(max_length=63, db_index=True)
    #: ``request:<id>``, ``job:<id>``, ``flow:<id>``, ``webhook:<id>`` or ``mail:<id>``.
    ref = fields.CharField(max_length=80)
    #: What opens the whole story (``traces.trace``): a request id, or a ``job:``/``flow:``/``event:``/``mail:`` reference.
    trace = fields.CharField(max_length=128, null=True)
    at = fields.DatetimeField(db_index=True)
    message = fields.TextField(default="")
    step = fields.CharField(max_length=300, null=True)
    status = fields.CharField(max_length=16, null=True)
    duration_ms = fields.FloatField(null=True)

    class Meta:
        table = "pb_issue_occurrences"
        unique_together = (("issue", "ref"),)
        ordering = ["-at"]


class IssueCursor(Model):
    """How far the collector has read one source (``api``, ``jobs`` …), by the rows' ``updated_at``."""

    source = fields.CharField(max_length=16, primary_key=True)
    position = fields.DatetimeField()

    class Meta:
        table = "pb_issue_cursors"


class IssueSettings(Model):
    """Who hears about an environment's issues, and about what."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, unique=True)
    recipients = AnyJSONField(default=list)
    notify_new = fields.BooleanField(default=True)
    notify_regressions = fields.BooleanField(default=True)

    class Meta:
        table = "pb_issue_settings"
