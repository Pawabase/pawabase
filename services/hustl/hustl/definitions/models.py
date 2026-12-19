"""What every kind of definition shares."""

from __future__ import annotations

from tortoise import fields

from hustl.platform.fields import Stamped


class Definition(Stamped):
    """Something a developer defines for one environment, named by ``env``."""

    env = fields.CharField(max_length=63)
    name = fields.CharField(max_length=128)
    description = fields.TextField(default="")

    class Meta:
        abstract = True


class DefinitionVersion(Stamped):
    """Counts an environment's definition changes, so every process knows when what it loaded is out of date."""

    env = fields.CharField(max_length=63, unique=True)
    version = fields.BigIntField(default=1)

    class Meta:
        table = "pb_definition_versions"


class UsageCounter(Stamped):
    """Metered usage of the project in one month (``period``, ``YYYY-MM``). Changed only by atomic increments."""

    project_id = fields.CharField(max_length=64)
    metric = fields.CharField(max_length=48)
    period = fields.CharField(max_length=7, default="")
    value = fields.BigIntField(default=0)

    class Meta:
        table = "pb_usage_counters"
        unique_together = (("project_id", "metric", "period"),)
