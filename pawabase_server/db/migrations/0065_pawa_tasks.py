"""Pawa tasks: instructions Pawa carries out on its own (on a schedule, or as a watched loop), and each run's record."""

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid


def _id():
    return fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)


def _stamps():
    return [("created_at", CreatedAtField()), ("updated_at", UpdatedAtField()), ("deleted_at", SoftDeleteField(null=True))]


class Migration(migrations.Migration):
    dependencies = [("models", "0064_inbound_calls")]

    initial = False

    operations = [
        ops.CreateModel(
            name="PawaTask",
            fields=[
                *_stamps(),
                ("id", _id()),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("name", fields.CharField(max_length=80)),
                ("instructions", fields.TextField()),
                ("how", fields.CharField(default="schedule", max_length=8)),
                ("cron", fields.CharField(null=True, max_length=120)),
                ("timezone", fields.CharField(null=True, max_length=64)),
                ("every_minutes", fields.IntField(null=True)),
                ("until", fields.TextField(null=True)),
                ("max_rounds", fields.IntField(default=10)),
                ("rounds_done", fields.IntField(default=0)),
                ("mode", fields.CharField(default="ask", max_length=8)),
                ("enabled", fields.BooleanField(default=True)),
                ("state", fields.CharField(db_index=True, default="idle", max_length=10)),
                ("paused_reason", fields.TextField(default="")),
                ("next_run_at", fields.DatetimeField(null=True, db_index=True)),
                ("last_run_at", fields.DatetimeField(null=True)),
                ("failures_in_row", fields.IntField(default=0)),
                ("actor", fields.CharField(default="", max_length=200)),
            ],
            options={"table": "pb_pawa_tasks", "app": "models", "pk_attr": "id", "unique_together": (("env", "name"),)},
            bases=["Model"],
        ),
        ops.CreateModel(
            name="PawaTaskRun",
            fields=[
                *_stamps(),
                ("id", _id()),
                (
                    "task",
                    fields.ForeignKeyField(
                        "models.PawaTask", source_field="task_id", db_constraint=True, to_field="id",
                        related_name="runs", on_delete=OnDelete.CASCADE,
                    ),
                ),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("round", fields.IntField(default=1)),
                ("status", fields.CharField(default="running", max_length=10)),
                ("summary", fields.TextField(default="")),
                ("error", fields.TextField(default="")),
                ("session_id", fields.CharField(null=True, max_length=26)),
                ("started_at", fields.DatetimeField()),
                ("finished_at", fields.DatetimeField(null=True)),
            ],
            options={"table": "pb_pawa_task_runs", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
