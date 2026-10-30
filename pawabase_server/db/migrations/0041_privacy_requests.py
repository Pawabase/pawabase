import functools
from json import dumps, loads

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField


class Migration(migrations.Migration):
    """Records of data requests about a person: exports and erasures."""

    dependencies = [("models", "0040_agent_keys")]

    operations = [
        ops.CreateModel(
            name="PrivacyRequest",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                ("id", fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("kind", fields.CharField(max_length=16)),
                ("status", fields.CharField(default="completed", max_length=16)),
                ("subject_id", fields.CharField(db_index=True, max_length=26)),
                ("subject_hash", fields.CharField(max_length=64)),
                ("requested_by", fields.CharField(default="admin", max_length=120)),
                ("result", AnyJSONField(default=dict, encoder=functools.partial(dumps, separators=(",", ":")), decoder=loads)),
                ("completed_at", fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
            ],
            options={"table": "pb_privacy_requests", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
