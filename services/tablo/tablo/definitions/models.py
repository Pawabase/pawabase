"""What a developer defines about data: tables with their API, reusable schemas, transformers. One row per definition and environment."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from tablo.platform.fields import AnyJSONField, ulid_pk


class _Definition(Model):
    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=128)
    description = fields.TextField(default="")

    class Meta:
        abstract = True


class SchemaDef(_Definition):
    """A reusable schema: field definitions (see ``definitions.fields``)."""

    fields_ = AnyJSONField(default=list, source_field="fields")

    class Meta:
        table = "pb_schemas"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class TransformerDef(_Definition):
    """A reusable declarative transformer."""

    definition = AnyJSONField(default=dict)

    class Meta:
        table = "pb_transformers"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class Resource(_Definition):
    """An application entity and its backend behaviour.

    Attributes:
        table: The table in the environment's database.
        primary_key, id_type: How records are identified (``integer`` or ``uuid``).
        fields_: Field definitions.
        operations: Per-operation settings: ``{"list": {"enabled": true,
            "policy": "public"}, "create": {...}}``. Operations are off until enabled.
        relations: ``[{"name": "author", "resource": "users", "field": "author_id",
            "type": "belongs_to"}]``, used by ``?expand=``.
        transformer: A transformer name or inline definition for responses.
        cache_ttl: Seconds to cache reads (0 is off). Writes invalidate.
        rate_limit: ``{"limit": 100, "window": 60}`` per client, or empty.
        events: Publish ``<resource>.created|updated|deleted`` events.
        realtime: Publish changes to the ``resource:<name>`` channel.
        capture: Also announce changes made outside the API (SQL, other services), by database triggers and an outbox.
        timestamps: Maintain ``created_at``/``updated_at`` columns.
        owner_field: Set this column to the caller's user id on create.
    """

    table = fields.CharField(max_length=128)
    primary_key = fields.CharField(max_length=64, default="id")
    id_type = fields.CharField(max_length=16, default="integer")
    fields_ = AnyJSONField(default=list, source_field="fields")
    operations = AnyJSONField(default=dict)
    relations = AnyJSONField(default=list)
    transformer = AnyJSONField(null=True)
    cache_ttl = fields.IntField(default=0)
    rate_limit = AnyJSONField(default=dict)
    events = fields.BooleanField(default=True)
    realtime = fields.BooleanField(default=False)
    capture = fields.BooleanField(default=False)
    timestamps = fields.BooleanField(default=True)
    owner_field = fields.CharField(max_length=64, null=True)
    #: Indexes beyond the single-column ones fields ask for: ``[{"name", "columns", "unique", "where", "method"}]`` (see ``engine/indexes.py``).
    indexes = AnyJSONField(null=True, default=list)
    tags = AnyJSONField(default=list)

    class Meta:
        table = "pb_resources"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class EnvironmentVersion(Model):
    """Counts changes to an environment's definitions, so every process knows when what it loaded is out of date."""

    env = fields.CharField(max_length=63, primary_key=True)
    version = fields.IntField(default=1)

    class Meta:
        table = "pb_environment_versions"
