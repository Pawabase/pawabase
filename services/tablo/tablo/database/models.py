"""Queries kept in Studio's SQL editor."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from tablo.platform.fields import ulid_pk


class SavedQuery(Model):
    """A SQL query the team keeps in Studio's SQL editor. Shared by everyone who can manage the environment.

    Not part of releases or the code: it is tooling for people working on the database, not application behaviour.
    """

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=120)
    description = fields.CharField(max_length=500, default="")
    sql = fields.TextField()
    #: Who saved it last (an email, or an API key id).
    updated_by = fields.CharField(max_length=255, null=True)

    class Meta:
        table = "pb_saved_queries"
        unique_together = (("env", "name"),)
        ordering = ["name"]
