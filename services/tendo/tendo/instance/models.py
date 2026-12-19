"""The one project this instance serves, as tendo keeps it."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from tendo.platform.fields import AnyJSONField


class Project(Model):
    """One row, whose id is ``TENDO_PROJECT_REF``. ``details`` holds the owner, the backup schedule and the archive it is paused into."""

    id = fields.CharField(max_length=64, primary_key=True)
    name = fields.CharField(max_length=120, default="")
    slug = fields.CharField(max_length=63, default="")
    details = AnyJSONField(default=dict)
    #: The plan's limits as last read from the registry, where they live (each environment's ``settings.project_limits``).
    limits = AnyJSONField(default=dict)

    class Meta:
        table = "pb_projects"
