import functools
from json import dumps, loads

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField


class Migration(migrations.Migration):
    """An API version served next to the live one: another environment's definitions, over this environment's tables."""

    dependencies = [("models", "0038_drop_versioning")]

    operations = [
        ops.CreateModel(
            name="ReleasedVersion",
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
                        related_name="released_versions",
                        on_delete=OnDelete.CASCADE,
                    ),
                ),
                ("name", fields.CharField(max_length=16)),
                ("source_env", fields.CharField(max_length=63)),
                (
                    "snapshot",
                    AnyJSONField(default=dict, encoder=functools.partial(dumps, separators=(",", ":")), decoder=loads),
                ),
                ("status", fields.CharField(default="active", max_length=16)),
                ("notes", fields.TextField(default="")),
                ("created_by", fields.CharField(null=True, max_length=255)),
                ("retired_at", fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
            ],
            options={
                "table": "pb_released_versions",
                "app": "models",
                "unique_together": (("environment", "name"),),
                "ordering": ["name"],
                "pk_attr": "id",
            },
            bases=["Model"],
        ),
    ]
