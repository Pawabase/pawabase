"""The public status page: its settings and the history behind its uptime."""

from __future__ import annotations

from tortoise import fields

from control.platform.fields import AnyJSONField, Stamped


class StatusPage(Stamped):
    """What an environment shows the public at /status."""

    enabled = fields.BooleanField(default=False)
    title = fields.CharField(max_length=120, default="Status")
    description = fields.TextField(default="")
    #: ``[{"name", "source", "description"}]``. A source is ``gateway``, ``api``, ``auth``, ``realtime``,
    #: ``workers`` or ``manual``.
    components = AnyJSONField(default=list)
    contact_url = fields.TextField(default="")

    class Meta:
        table = "pb_status_pages"


class StatusSample(Stamped):
    """One look at one component, for the uptime history."""

    component = fields.CharField(max_length=64)
    at = fields.DatetimeField(db_index=True)
    ok = fields.BooleanField(default=True)

    class Meta:
        table = "pb_status_samples"
