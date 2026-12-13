"""Issues: failures grouped by fingerprint, the occurrences counted against them, the collector's read positions, and who is told."""

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField


def _id():
    return fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)


def _stamps():
    return [("created_at", CreatedAtField()), ("updated_at", UpdatedAtField()), ("deleted_at", SoftDeleteField(null=True))]


class Migration(migrations.Migration):
    dependencies = [("models", "0061_builder_session_charge")]

    initial = False

    operations = [
        ops.CreateModel(
            name="Issue",
            fields=[
                *_stamps(),
                ("id", _id()),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("fingerprint", fields.CharField(max_length=40)),
                ("service", fields.CharField(db_index=True, max_length=16)),
                ("kind", fields.CharField(max_length=200)),
                ("title", fields.CharField(max_length=300)),
                ("culprit", fields.CharField(default="", max_length=300)),
                ("message", fields.TextField(default="")),
                ("status", fields.CharField(db_index=True, default="unresolved", max_length=16)),
                ("first_seen", fields.DatetimeField()),
                ("last_seen", fields.DatetimeField(db_index=True)),
                ("count", fields.BigIntField(default=0)),
                ("last_trace", fields.CharField(null=True, max_length=128)),
                ("resolved_at", fields.DatetimeField(null=True)),
                ("resolved_by", fields.CharField(null=True, max_length=255)),
                ("ignored_until", fields.DatetimeField(null=True)),
                ("regressed_at", fields.DatetimeField(null=True)),
                ("times_regressed", fields.IntField(default=0)),
                ("assignee", fields.CharField(null=True, max_length=255)),
                ("notified_at", fields.DatetimeField(null=True)),
            ],
            options={"table": "pb_issues", "app": "models", "pk_attr": "id", "unique_together": (("env", "fingerprint"),)},
            bases=["Model"],
        ),
        ops.CreateModel(
            name="IssueOccurrence",
            fields=[
                *_stamps(),
                ("id", _id()),
                (
                    "issue",
                    fields.ForeignKeyField(
                        "models.Issue", source_field="issue_id", db_constraint=True, to_field="id",
                        related_name="occurrences", on_delete=OnDelete.CASCADE,
                    ),
                ),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("ref", fields.CharField(max_length=80)),
                ("trace", fields.CharField(null=True, max_length=128)),
                ("at", fields.DatetimeField(db_index=True)),
                ("message", fields.TextField(default="")),
                ("step", fields.CharField(null=True, max_length=300)),
                ("status", fields.CharField(null=True, max_length=16)),
                ("duration_ms", fields.FloatField(null=True)),
            ],
            options={"table": "pb_issue_occurrences", "app": "models", "pk_attr": "id", "unique_together": (("issue", "ref"),)},
            bases=["Model"],
        ),
        ops.CreateModel(
            name="IssueCursor",
            fields=[
                *_stamps(),
                ("source", fields.CharField(primary_key=True, unique=True, db_index=True, max_length=16)),
                ("position", fields.DatetimeField()),
            ],
            options={"table": "pb_issue_cursors", "app": "models", "pk_attr": "source"},
            bases=["Model"],
        ),
        ops.CreateModel(
            name="IssueSettings",
            fields=[
                *_stamps(),
                ("id", _id()),
                ("env", fields.CharField(unique=True, max_length=63)),
                ("recipients", AnyJSONField(default=list)),
                ("notify_new", fields.BooleanField(default=True)),
                ("notify_regressions", fields.BooleanField(default=True)),
            ],
            options={"table": "pb_issue_settings", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
