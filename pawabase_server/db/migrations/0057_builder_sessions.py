"""The builder's conversations (``builder/``)."""

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField


def _id():
    return fields.CharField(
        primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26
    )


class Migration(migrations.Migration):
    dependencies = [("models", "0056_code_variables")]

    operations = [
        ops.CreateModel(
            name="BuilderSession",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                ("id", _id()),
                ("env", fields.CharField(max_length=63, db_index=True)),
                ("title", fields.CharField(default="", max_length=200)),
                ("mode", fields.CharField(default="ask", max_length=8)),
                ("status", fields.CharField(default="idle", max_length=10)),
                ("messages", AnyJSONField(default=list)),
                ("events", AnyJSONField(default=list)),
                ("changes", AnyJSONField(default=list)),
                ("pending", AnyJSONField(default=list)),
                ("error", fields.TextField(default="")),
                ("actor", fields.CharField(default="", max_length=200)),
                ("input_tokens", fields.IntField(default=0)),
                ("output_tokens", fields.IntField(default=0)),
            ],
            options={
                "table": "pb_builder_sessions",
                "app": "models",
                "indexes": (("env", "updated_at"),),
                "pk_attr": "id",
            },
            bases=["Model"],
        ),
    ]
