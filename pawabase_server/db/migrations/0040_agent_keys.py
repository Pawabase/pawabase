from sillo.record.fields import CreatedAtField, SoftDeleteField, UpdatedAtField
from tortoise import fields, migrations
from tortoise.migrations import operations as ops

from pawabase_server.core.ids import new_ulid


class Migration(migrations.Migration):
    """API keys for the agent service."""

    dependencies = [("models", "0039_released_versions")]

    operations = [
        ops.CreateModel(
            name="AgentKey",
            fields=[
                ("created_at", CreatedAtField()),
                ("updated_at", UpdatedAtField()),
                ("deleted_at", SoftDeleteField(null=True)),
                ("id", fields.CharField(primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26)),
                ("name", fields.CharField(max_length=120)),
                ("secret_hash", fields.CharField(max_length=64)),
                ("role", fields.CharField(default="admin", max_length=16)),
                ("last_used_at", fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
                ("revoked_at", fields.DatetimeField(null=True, auto_now=False, auto_now_add=False)),
            ],
            options={"table": "pb_agent_keys", "app": "models", "pk_attr": "id"},
            bases=["Model"],
        ),
    ]
