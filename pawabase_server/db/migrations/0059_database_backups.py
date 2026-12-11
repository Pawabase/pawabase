import functools
from json import dumps, loads

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField

"""The list of database backups kept in the central backup bucket (backup.central), in the installation's own database."""


def _json(default):
    return AnyJSONField(
        default=default, encoder=functools.partial(dumps, separators=(",", ":")), decoder=loads
    )


class Migration(migrations.Migration):
    dependencies = [("models", "0058_tenancy")]

    initial = False

    operations = [
        ops.CreateModel(
            name="DatabaseBackup",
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
                ("project_name", fields.CharField(default="", max_length=120)),
                ("owner_ref", fields.CharField(default="", max_length=64)),
                ("owner_slug", fields.CharField(default="", max_length=63)),
                ("owner_name", fields.CharField(default="", max_length=120)),
                ("trigger", fields.CharField(default="scheduled", max_length=16)),
                ("note", fields.CharField(default="", max_length=300)),
                ("status", fields.CharField(default="running", max_length=12)),
                ("storage_key", fields.CharField(default="", max_length=400)),
                ("manifest_key", fields.CharField(default="", max_length=400)),
                ("dump_bytes", fields.BigIntField(default=0)),
                ("stored_bytes", fields.BigIntField(default=0)),
                ("sha256", fields.CharField(default="", max_length=64)),
                ("encrypted", fields.BooleanField(default=True)),
                ("schemas", _json(list)),
                ("counts", _json(dict)),
                ("pg_version", fields.CharField(default="", max_length=40)),
                ("pawabase_version", fields.CharField(default="", max_length=24)),
                ("error", fields.TextField(default="", unique=False)),
                ("started_at", fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
                (
                    "finished_at",
                    fields.DatetimeField(null=True, auto_now=False, auto_now_add=False),
                ),
                (
                    "verified_at",
                    fields.DatetimeField(null=True, auto_now=False, auto_now_add=False),
                ),
                ("verify_status", fields.CharField(default="", max_length=12)),
                ("verify_detail", fields.TextField(default="", unique=False)),
                ("pinned", fields.BooleanField(default=False)),
            ],
            options={"table": "pb_database_backups", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
