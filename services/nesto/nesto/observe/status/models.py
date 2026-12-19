"""The public status page: its settings, its incidents and the history behind its uptime."""

from __future__ import annotations

from tortoise import fields

from nesto.platform.fields import AnyJSONField, Stamped


class StatusPage(Stamped):
    """What an environment shows the public at /status."""

    env = fields.CharField(max_length=63, unique=True)
    enabled = fields.BooleanField(default=False)
    title = fields.CharField(max_length=120, default="Status")
    description = fields.TextField(default="")
    #: ``[{"name", "source", "description"}]``. A source is ``gateway``, ``api``, ``auth``, ``realtime``,
    #: ``workers`` or ``manual``.
    components = AnyJSONField(default=list)
    contact_url = fields.TextField(default="")

    class Meta:
        table = "pb_status_pages"


class StatusIncident(Stamped):
    env = fields.CharField(max_length=63, db_index=True)
    title = fields.CharField(max_length=200)
    #: ``investigating``, ``identified``, ``monitoring`` or ``resolved``.
    status = fields.CharField(max_length=16, default="investigating")
    #: ``none``, ``minor``, ``major`` or ``critical``.
    impact = fields.CharField(max_length=16, default="minor")
    components = AnyJSONField(default=list)
    #: ``[{"at", "status", "message"}]``, oldest first.
    updates = AnyJSONField(default=list)
    resolved_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_status_incidents"
        ordering = ["-id"]


class StatusSample(Stamped):
    """One look at one component, for the uptime history."""

    env = fields.CharField(max_length=63)
    component = fields.CharField(max_length=64)
    at = fields.DatetimeField(db_index=True)
    ok = fields.BooleanField(default=True)

    class Meta:
        table = "pb_status_samples"
