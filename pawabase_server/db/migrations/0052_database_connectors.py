"""Database connectors: a program next to the owner's database that lets a project use it without Pawabase holding its credentials."""

import functools
from json import dumps, loads

from sillo.record.fields import SoftDeleteField
from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField


def _json():
    return AnyJSONField(default=dict, encoder=functools.partial(dumps, separators=(",", ":")), decoder=loads)


class Migration(migrations.Migration):
    dependencies = [("models", "0051_integrations")]

    operations = [
        ops.CreateModel(
            name="DatabaseConnector",
            fields=[
                ("id", fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)),
                (
                    "project",
                    fields.ForeignKeyField(
                        "models.Project",
                        source_field="project_id",
                        db_constraint=True,
                        to_field="id",
                        related_name="connectors",
                        on_delete=OnDelete.CASCADE,
                    ),
                ),
                ("name", fields.CharField(max_length=80, default="connector")),
                ("status", fields.CharField(max_length=16, default="pending", db_index=True)),
                ("enroll_hash", fields.CharField(max_length=64, null=True, db_index=True)),
                ("enroll_expires_at", fields.DatetimeField(null=True)),
                ("key_hash", fields.CharField(max_length=64, null=True)),
                ("local_host", fields.CharField(max_length=64, null=True)),
                ("local_port", fields.IntField(null=True)),
                ("local_secret", fields.TextField(null=True)),
                ("instance", fields.CharField(max_length=120, null=True)),
                ("session", fields.CharField(max_length=26, null=True)),
                ("version", fields.CharField(max_length=40, null=True)),
                ("info", _json()),
                ("last_error", fields.CharField(max_length=500, null=True)),
                ("connected_at", fields.DatetimeField(null=True)),
                ("last_seen_at", fields.DatetimeField(null=True)),
                ("previous_ref", fields.TextField(null=True)),
                ("previous_mode", fields.CharField(max_length=16, null=True)),
                ("created_at", fields.DatetimeField(auto_now_add=True)),
                ("updated_at", fields.DatetimeField(auto_now=True)),
                ("deleted_at", SoftDeleteField(null=True)),
            ],
            options={"table": "pb_database_connectors", "app": "models", "pk_attr": "id", "ordering": ["-created_at"]},
            bases=["Model"],
        ),
    ]
