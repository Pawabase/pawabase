"""Integrations installed in an environment (Bachs payments first): Pawabase's own record of them, with sealed credentials."""

import functools
from json import dumps, loads

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField


def _json():
    return AnyJSONField(default=dict, encoder=functools.partial(dumps, separators=(",", ":")), decoder=loads)


class Migration(migrations.Migration):
    dependencies = [("models", "0050_snapshot_verification")]

    operations = [
        ops.CreateModel(
            name="Integration",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                ("id", fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)),
                (
                    "environment",
                    fields.ForeignKeyField(
                        "models.Environment",
                        source_field="environment_id",
                        db_constraint=True,
                        to_field="id",
                        related_name="integrations",
                        on_delete=OnDelete.CASCADE,
                    ),
                ),
                ("key", fields.CharField(max_length=40)),
                ("version", fields.IntField(default=1)),
                ("config", _json()),
                ("credentials", fields.TextField(null=True)),
                ("state", _json()),
            ],
            options={
                "table": "pb_integrations",
                "app": "models",
                "unique_together": (("environment", "key"),),
                "pk_attr": "id",
            },
            bases=["Model"],
        ),
    ]
