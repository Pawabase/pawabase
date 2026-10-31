"""The AI gateway's records: model providers, the models an environment exposes, and a log of calls."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField


class AiProvider(Model):
    """A company or server that runs models, and the key to use it. The key is sealed for the environment and never returned."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    name = fields.CharField(max_length=63)
    #: ``openai``, ``anthropic``, ``gemini``, ``mistral``, ``groq`` or ``openai_compatible`` (see ``ai/catalog.py``).
    kind = fields.CharField(max_length=32)
    #: Where to reach it. Empty means the kind's own address; ``openai_compatible`` needs one.
    base_url = fields.CharField(max_length=500, default="")
    key_ciphertext = fields.TextField(default="")
    enabled = fields.BooleanField(default=True)
    created_by = fields.CharField(max_length=120, default="admin")

    class Meta:
        table = "pb_ai_providers"
        unique_together = (("env", "name"),)
        ordering = ["name"]


class AiModel(Model):
    """A model clients ask for by ``alias``, and which provider's model answers."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    alias = fields.CharField(max_length=63)
    provider = fields.ForeignKeyField(
        "models.AiProvider", related_name="models", on_delete=fields.CASCADE
    )
    #: The provider's own name for the model (``gpt-4o-mini``).
    upstream = fields.CharField(max_length=200)
    #: ``chat`` or ``embedding``.
    kind = fields.CharField(max_length=16, default="chat")
    description = fields.CharField(max_length=300, default="")
    #: Who may call it, as a policy reference (``service``, ``authenticated``, ``public``, a named policy).
    policy = AnyJSONField(default="service")
    #: Defaults merged under a request's own settings (``temperature``, ``max_tokens``, a ``system`` prompt).
    params = AnyJSONField(default=dict)
    #: The size of the vectors an embedding model returns, when known.
    dimensions = fields.IntField(null=True)
    #: USD per million tokens, for cost reporting.
    input_price = fields.FloatField(null=True)
    output_price = fields.FloatField(null=True)
    #: Another alias to try when this one fails.
    fallback = fields.CharField(max_length=63, null=True)
    enabled = fields.BooleanField(default=True)

    class Meta:
        table = "pb_ai_models"
        unique_together = (("env", "alias"),)
        ordering = ["alias"]


class AiRequest(Model):
    """One call through the gateway. It records what was asked of which model and what it cost, never the prompt or the answer."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    alias = fields.CharField(max_length=63)
    provider = fields.CharField(max_length=63, default="")
    upstream = fields.CharField(max_length=200, default="")
    kind = fields.CharField(max_length=16, default="chat")
    status = fields.IntField(default=200)
    ok = fields.BooleanField(default=True)
    latency_ms = fields.IntField(default=0)
    input_tokens = fields.IntField(default=0)
    output_tokens = fields.IntField(default=0)
    cost = fields.FloatField(default=0.0)
    #: A short reason for a failure, never provider output that could echo a prompt.
    error = fields.CharField(max_length=200, default="")
    actor = fields.CharField(max_length=120, default="")
    source = fields.CharField(max_length=32, default="api")

    class Meta:
        table = "pb_ai_requests"
        ordering = ["-id"]
        indexes = (("env", "created_at"),)
