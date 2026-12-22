"""The record of changes to a resource's table: what was applied, by whom, and how to undo it."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from tablo.platform.fields import AnyJSONField, ulid_pk


class SchemaMigration(Model):
    """One change made to a resource's table in the instance's database."""

    id = ulid_pk()
    resource = fields.CharField(max_length=120, db_index=True)
    table_name = fields.CharField(max_length=63)
    #: 1, 2, 3 … per resource: the order the changes were made in.
    number = fields.IntField()
    #: ``apply`` for a change to the table, ``rollback`` for undoing one.
    kind = fields.CharField(max_length=16, default="apply")
    #: ``applied``, ``failed`` or ``rolled_back`` (an ``apply`` that was undone).
    status = fields.CharField(max_length=16, default="applied")
    #: Where it came from: ``studio``, ``api``, ``restore`` or ``rollback``.
    source = fields.CharField(max_length=24, default="studio")
    summary = fields.CharField(max_length=300, default="")
    #: What changed: ``[{"id", "op", "column", "detail", "safe"}]``.
    changes = AnyJSONField(default=list)
    #: The statements that ran, in order, and the ones that undo them, in the order to run.
    up = AnyJSONField(default=list)
    down = AnyJSONField(default=list)
    #: Columns or tables a rollback depends on: they are kept until the migration is purged.
    needs = AnyJSONField(default=list)
    #: The columns the table had once this was applied.
    columns = AnyJSONField(default=list)
    #: The resource's definition as it was before this change, so reverting the table also puts the definition back.
    before = AnyJSONField(null=True)
    error = fields.TextField(null=True)
    actor = fields.CharField(max_length=120, null=True)
    #: The migration this rolled back, or the rollback that undid this one.
    related_id = fields.CharField(max_length=26, null=True)

    class Meta:
        table = "pb_schema_migrations"
        schema = "meta"
        unique_together = (("resource", "number"),)
        ordering = ["-number"]
