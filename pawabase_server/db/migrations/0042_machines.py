import functools
from json import dumps, loads

from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.fields.base import OnDelete
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid
from pawabase_server.db.fields import AnyJSONField

_json = {"encoder": functools.partial(dumps, separators=(",", ":")), "decoder": loads}


class Migration(migrations.Migration):
    """Machine identities: services and agents, and the keys they sign in with."""

    dependencies = [("models", "0041_privacy_requests")]

    operations = [
        ops.CreateModel(
            name="Machine",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                ("id", fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("name", fields.CharField(max_length=120)),
                ("kind", fields.CharField(default="service", max_length=16)),
                ("description", fields.CharField(default="", max_length=500)),
                ("roles", AnyJSONField(default=list, **_json)),
                ("permissions", AnyJSONField(default=list, **_json)),
                ("org", fields.CharField(null=True, max_length=63)),
                ("app_metadata", AnyJSONField(default=dict, **_json)),
                ("created_by", fields.CharField(default="admin", max_length=120)),
                ("disabled_at", fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
            ],
            options={"table": "pb_machines", "app": "models", "unique_together": (("env", "name"),), "pk_attr": "id"},
            bases=["Model"],
        ),
        ops.CreateModel(
            name="MachineKey",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                ("id", fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)),
                ("machine", fields.ForeignKeyField("models.Machine", source_field="machine_id", db_constraint=True, to_field="id", related_name="keys", on_delete=OnDelete.CASCADE)),
                ("name", fields.CharField(default="", max_length=120)),
                ("prefix", fields.CharField(max_length=24)),
                ("key_hash", fields.CharField(unique=True, db_index=True, max_length=128)),
                ("scopes", AnyJSONField(default=list, **_json)),
                ("expires_at", fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
                ("last_used_at", fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
                ("last_ip", fields.CharField(null=True, max_length=64)),
                ("use_count", fields.IntField(default=0)),
                ("revoked_at", fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
            ],
            options={"table": "pb_machine_keys", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
