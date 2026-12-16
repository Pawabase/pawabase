"""Moving a project in from Supabase or Appwrite: one record per attempt."""

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField


def _id():
    return fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)


def _stamps():
    return [("created_at", CreatedAtField()), ("updated_at", UpdatedAtField()), ("deleted_at", SoftDeleteField(null=True))]


class Migration(migrations.Migration):
    dependencies = [("models", "0065_pawa_tasks")]

    initial = False

    operations = [
        ops.CreateModel(
            name="ImportRun",
            fields=[
                *_stamps(),
                ("id", _id()),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("source", fields.CharField(max_length=16)),
                ("project", fields.CharField(default="", max_length=200)),
                ("state", fields.CharField(db_index=True, default="ready", max_length=10)),
                ("credentials", fields.TextField(default="")),
                ("secrets", fields.TextField(default="")),
                ("snapshot", AnyJSONField(default=dict)),
                ("files", AnyJSONField(default=dict)),
                ("plan", AnyJSONField(default=dict)),
                ("parts", AnyJSONField(default=list)),
                ("progress", AnyJSONField(default=dict)),
                ("results", AnyJSONField(default=dict)),
                ("deployed", fields.BooleanField(default=False)),
                ("backup_snapshot_id", fields.CharField(null=True, max_length=26)),
                ("error", fields.TextField(default="")),
                ("actor", fields.CharField(default="", max_length=200)),
                ("started_at", fields.DatetimeField(null=True)),
                ("finished_at", fields.DatetimeField(null=True)),
            ],
            options={"table": "pb_import_runs", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
