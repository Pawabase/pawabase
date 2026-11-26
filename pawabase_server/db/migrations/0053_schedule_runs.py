"""Schedule run history: one row per firing (queued, emitted, skipped, over the plan's flow runs, or failed)."""

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid


class Migration(migrations.Migration):
    dependencies = [("models", "0052_database_connectors")]

    operations = [
        ops.CreateModel(
            name="ScheduleRun",
            fields=[
                ("id", fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)),
                ("env", fields.CharField(max_length=63)),
                ("schedule", fields.CharField(max_length=200)),
                ("fired_at", fields.DatetimeField(auto_now_add=True)),
                ("status", fields.CharField(max_length=16)),
                ("manual", fields.BooleanField(default=False)),
                ("job_id", fields.CharField(max_length=64, null=True)),
                ("error", fields.TextField(null=True)),
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
            ],
            options={
                "table": "pb_schedule_runs",
                "app": "models",
                "pk_attr": "id",
                "indexes": (("env", "schedule", "fired_at"),),
            },
            bases=["Model"],
        ),
    ]
