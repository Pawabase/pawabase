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
        (
            "id",
            fields.CharField(
                primary_key=True, default=new_ulid, unique=True, db_index=True, max_length=26
            ),
        ),
    ]


def _definition():
    return [
        *_base(),
        ("name", fields.CharField(max_length=128)),
        ("description", fields.TextField(default="")),
    ]


def _environment(related):
    return (
        "environment",
        fields.ForeignKeyField(
            "models.Environment",
            source_field="environment_id",
            db_constraint=True,
            to_field="id",
            related_name=related,
            on_delete=OnDelete.CASCADE,
        ),
    )


class Migration(migrations.Migration):
    """Agents, knowledge bases and connections, with the documents and runs they leave behind."""

    dependencies = [("models", "0043_ai_gateway")]

    operations = [
        ops.CreateModel(
            name="Agent",
            fields=[
                *_definition(),
                _environment("agents"),
                ("model", fields.CharField(max_length=63)),
                ("instructions", fields.TextField(default="")),
                ("tools", AnyJSONField(default=list, **_json)),
                ("knowledge", AnyJSONField(default=list, **_json)),
                ("policy", AnyJSONField(default="service", **_json)),
                ("run_as", fields.CharField(default="caller", max_length=16)),
                ("approval_policy", AnyJSONField(null=True, **_json)),
                ("limits", AnyJSONField(default=dict, **_json)),
                ("params", AnyJSONField(default=dict, **_json)),
                ("enabled", fields.BooleanField(default=True)),
            ],
            options={
                "table": "pb_agents",
                "app": "models",
                "unique_together": (("environment", "name"),),
                "ordering": ["name"],
                "pk_attr": "id",
            },
            bases=["_Definition"],
        ),
        ops.CreateModel(
            name="KnowledgeBase",
            fields=[
                *_definition(),
                _environment("knowledge_bases"),
                ("embedding_model", fields.CharField(max_length=63)),
                ("policy", AnyJSONField(default="service", **_json)),
                ("chunk_size", fields.IntField(default=1200)),
                ("chunk_overlap", fields.IntField(default=150)),
            ],
            options={
                "table": "pb_knowledge_bases",
                "app": "models",
                "unique_together": (("environment", "name"),),
                "ordering": ["name"],
                "pk_attr": "id",
            },
            bases=["_Definition"],
        ),
        ops.CreateModel(
            name="Connection",
            fields=[
                *_definition(),
                _environment("connections"),
                ("kind", fields.CharField(max_length=32)),
                ("config", AnyJSONField(default=dict, **_json)),
                ("secret", fields.CharField(default="", max_length=128)),
                ("enabled", fields.BooleanField(default=True)),
            ],
            options={
                "table": "pb_connections",
                "app": "models",
                "unique_together": (("environment", "name"),),
                "ordering": ["name"],
                "pk_attr": "id",
            },
            bases=["_Definition"],
        ),
        ops.CreateModel(
            name="KnowledgeDocument",
            fields=[
                *_base(),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("knowledge_base", fields.CharField(db_index=True, max_length=128)),
                ("title", fields.CharField(default="", max_length=300)),
                ("source", fields.CharField(default="text", max_length=16)),
                ("source_ref", fields.CharField(default="", max_length=1000)),
                ("status", fields.CharField(default="pending", max_length=16)),
                ("error", fields.CharField(default="", max_length=500)),
                ("content", fields.TextField(default="")),
                ("content_hash", fields.CharField(default="", max_length=64)),
                ("chunks", fields.IntField(default=0)),
                ("owner_id", fields.CharField(default="", max_length=128)),
                ("metadata", AnyJSONField(default=dict, **_json)),
                ("created_by", fields.CharField(default="", max_length=128)),
            ],
            options={
                "table": "pb_knowledge_documents",
                "app": "models",
                "ordering": ["-id"],
                "pk_attr": "id",
            },
            bases=["Model"],
        ),
        ops.CreateModel(
            name="AgentRun",
            fields=[
                *_base(),
                ("env", fields.CharField(db_index=True, max_length=63)),
                ("agent", fields.CharField(db_index=True, max_length=128)),
                ("thread_id", fields.CharField(db_index=True, max_length=26)),
                ("parent_run_id", fields.CharField(null=True, max_length=26)),
                ("status", fields.CharField(db_index=True, default="running", max_length=16)),
                ("input", fields.TextField(default="")),
                ("output", fields.TextField(default="")),
                ("error", fields.CharField(default="", max_length=500)),
                ("messages", AnyJSONField(default=list, **_json)),
                ("thread_messages", fields.IntField(default=0)),
                ("steps", AnyJSONField(default=list, **_json)),
                ("pending", AnyJSONField(default=list, **_json)),
                ("decisions", AnyJSONField(default=dict, **_json)),
                ("caller", AnyJSONField(default=dict, **_json)),
                ("actor", fields.CharField(default="", max_length=128)),
                ("source", fields.CharField(default="api", max_length=16)),
                ("tainted", fields.BooleanField(default=False)),
                ("step_count", fields.IntField(default=0)),
                ("input_tokens", fields.IntField(default=0)),
                ("output_tokens", fields.IntField(default=0)),
                ("cost", fields.FloatField(default=0.0)),
                ("depth", fields.IntField(default=0)),
                ("finished_at", fields.DatetimeField(null=True)),
            ],
            options={
                "table": "pb_agent_runs",
                "app": "models",
                "ordering": ["-id"],
                "pk_attr": "id",
            },
            bases=["Model"],
        ),
    ]
