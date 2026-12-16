"""Inbound calls: every call to an inbound webhook, kept so Studio can show what arrived, why one was refused, and replay it."""

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField


class Migration(migrations.Migration):
    dependencies = [("models", "0063_request_log_full_paths")]

    initial = False

    operations = [
        ops.CreateModel(
            name="InboundCall",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                ("id", fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("hook", fields.CharField(db_index=True, max_length=128)),
                ("status", fields.CharField(db_index=True, max_length=16)),
                ("http_status", fields.IntField()),
                ("error", fields.TextField(null=True)),
                ("headers", AnyJSONField(default=dict)),
                ("body", fields.TextField(null=True)),
                ("body_bytes", fields.IntField(default=0)),
                ("truncated", fields.BooleanField(default=False)),
                ("target_type", fields.CharField(default="", max_length=16)),
                ("target", fields.CharField(default="", max_length=255)),
                ("result", AnyJSONField(null=True)),
                ("ip", fields.CharField(null=True, max_length=64)),
                ("replay_of", fields.CharField(null=True, max_length=26)),
            ],
            options={"table": "pb_inbound_calls", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
