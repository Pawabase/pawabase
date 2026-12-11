import functools
from json import dumps, loads

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField

"""What happened to a project's database backups (backup.central), in the installation's own database."""


def _json(default):
    return AnyJSONField(
        default=default, encoder=functools.partial(dumps, separators=(",", ":")), decoder=loads
    )


class Migration(migrations.Migration):
    dependencies = [("models", "0059_database_backups")]

    initial = False

    operations = [
        ops.CreateModel(
            name="DatabaseBackupLog",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                (
                    "id",
                    fields.CharField(
                        primary_key=True,
                        default=new_ulid,
                        unique=True,
                        db_index=True,
                        max_length=26,
                    ),
                ),
                ("project_id", fields.CharField(db_index=True, max_length=64)),
                ("project_slug", fields.CharField(default="", max_length=63)),
                ("owner_slug", fields.CharField(default="", max_length=63)),
                ("backup_id", fields.CharField(default="", max_length=26)),
                ("kind", fields.CharField(default="backup", max_length=12)),
                ("level", fields.CharField(default="info", max_length=8)),
                ("message", fields.CharField(default="", max_length=400)),
                ("actor", fields.CharField(default="system", max_length=120)),
                ("detail", _json(dict)),
            ],
            options={"table": "pb_database_backup_logs", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
