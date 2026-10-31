import functools
from json import dumps, loads

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField

_json = {"encoder": functools.partial(dumps, separators=(",", ":")), "decoder": loads}


def _base():
    return [
        ("created_at", CreatedAtField()),
        ("updated_at", UpdatedAtField()),
        ("deleted_at", SoftDeleteField(null=True)),
        ("id", fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)),
    ]


class Migration(migrations.Migration):
    """The AI gateway: providers, the models an environment exposes, and a log of calls."""

    dependencies = [("models", "0042_machines")]

    operations = [
        ops.CreateModel(
            name="AiProvider",
            fields=[
                *_base(),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("name", fields.CharField(max_length=63)),
                ("kind", fields.CharField(max_length=32)),
                ("base_url", fields.CharField(default="", max_length=500)),
                ("key_ciphertext", fields.TextField(default="")),
                ("enabled", fields.BooleanField(default=True)),
                ("created_by", fields.CharField(default="admin", max_length=120)),
            ],
            options={"table": "pb_ai_providers", "app": "models", "unique_together": (("env", "name"),), "pk_attr": "id"},
            bases=["Model"],
        ),
        ops.CreateModel(
            name="AiModel",
            fields=[
                *_base(),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("alias", fields.CharField(max_length=63)),
                ("provider", fields.ForeignKeyField("models.AiProvider", source_field="provider_id", db_constraint=True, to_field="id", related_name="models", on_delete=OnDelete.CASCADE)),
                ("upstream", fields.CharField(max_length=200)),
                ("kind", fields.CharField(default="chat", max_length=16)),
                ("description", fields.CharField(default="", max_length=300)),
                ("policy", AnyJSONField(default="service", **_json)),
                ("params", AnyJSONField(default=dict, **_json)),
                ("dimensions", fields.IntField(null=True)),
                ("input_price", fields.FloatField(null=True)),
                ("output_price", fields.FloatField(null=True)),
                ("fallback", fields.CharField(null=True, max_length=63)),
                ("enabled", fields.BooleanField(default=True)),
            ],
            options={"table": "pb_ai_models", "app": "models", "unique_together": (("env", "alias"),), "pk_attr": "id"},
            bases=["Model"],
        ),
        ops.CreateModel(
            name="AiRequest",
            fields=[
                *_base(),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("alias", fields.CharField(max_length=63)),
                ("provider", fields.CharField(default="", max_length=63)),
                ("upstream", fields.CharField(default="", max_length=200)),
                ("kind", fields.CharField(default="chat", max_length=16)),
                ("status", fields.IntField(default=200)),
                ("ok", fields.BooleanField(default=True)),
                ("latency_ms", fields.IntField(default=0)),
                ("input_tokens", fields.IntField(default=0)),
                ("output_tokens", fields.IntField(default=0)),
                ("cost", fields.FloatField(default=0.0)),
                ("error", fields.CharField(default="", max_length=200)),
                ("actor", fields.CharField(default="", max_length=120)),
                ("source", fields.CharField(default="api", max_length=32)),
            ],
            options={"table": "pb_ai_requests", "app": "models", "indexes": (("env", "created_at"),), "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
