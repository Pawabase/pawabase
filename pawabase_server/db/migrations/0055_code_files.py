"""``.pwa`` files (Pawabase as code) and the history of deploying them."""

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField


def _id():
    return fields.CharField(
        primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26
    )


def _environment(related_name):
    return fields.ForeignKeyField(
        "models.Environment",
        source_field="environment_id",
        null=False,
        db_constraint=True,
        to_field="id",
        related_name=related_name,
        on_delete=OnDelete.CASCADE,
    )


class Migration(migrations.Migration):
    dependencies = [("models", "0054_publishable_key_values")]

    operations = [
        ops.CreateModel(
            name="CodeFile",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                ("id", _id()),
                ("name", fields.CharField(max_length=128)),
                ("description", fields.TextField(default="")),
                ("environment", _environment("code_files")),
                ("source", fields.TextField(default="")),
            ],
            options={
                "table": "pb_code_files",
                "app": "models",
                "unique_together": (("environment", "name"),),
                "pk_attr": "id",
            },
            bases=["_Definition"],
        ),
        ops.CreateModel(
            name="CodeDeploy",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                ("id", _id()),
                ("environment", _environment("code_deploys")),
                ("files", AnyJSONField(default=dict)),
                ("previous", AnyJSONField(default=dict)),
                ("changes", AnyJSONField(default=list)),
                ("actor", fields.CharField(default="", max_length=200)),
                ("note", fields.CharField(default="", max_length=300)),
            ],
            options={"table": "pb_code_deploys", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
