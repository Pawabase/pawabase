"""Agents: what they are (definitions, promoted like flows), what they know, what they connect to, and what they did."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField
from pawabase_server.db.models.definitions import _Definition

#: Marks the tables that hold knowledge bases: they aren't anyone's to see or copy, and make themselves when needed.
KNOWLEDGE_TAG = "knowledge"


class Agent(_Definition):
    """A model with instructions, tools and knowledge, and the rules for who may run it and how far it may go.

    Attributes:
        model: The chat model's alias.
        tools: What it may do: ``[{"kind": "table" | "flow" | "web_search" | "web_fetch" | "notion" | "mcp" | "agent", ...}]``.
        knowledge: Names of the knowledge bases it may search.
        policy: Who may run it, as a policy reference.
        run_as: ``caller`` holds its tools to the rules of whoever asked; ``service`` trusts them.
        approval_policy: Who may approve its calls, as well as whoever started the run. ``None`` means only them.
        limits: ``max_steps``, ``max_seconds``, ``max_tokens``, ``max_cost``, and ``guard_untrusted`` (see ``ai/agents/tools.py``).
        params: Model settings: ``temperature``, ``max_tokens``, ``top_p``.
    """

    environment = fields.ForeignKeyField(
        "models.Environment", related_name="agents", on_delete=fields.CASCADE
    )
    model = fields.CharField(max_length=63)
    instructions = fields.TextField(default="")
    tools = AnyJSONField(default=list)
    knowledge = AnyJSONField(default=list)
    policy = AnyJSONField(default="service")
    run_as = fields.CharField(max_length=16, default="caller")
    approval_policy = AnyJSONField(null=True)
    limits = AnyJSONField(default=dict)
    params = AnyJSONField(default=dict)
    enabled = fields.BooleanField(default=True)

    class Meta:
        table = "pb_agents"
        unique_together = (("environment", "name"),)
        ordering = ["name"]


class KnowledgeBase(_Definition):
    """Documents an agent can search. Their chunks live in a table of the environment's own database, so they are its data."""

    environment = fields.ForeignKeyField(
        "models.Environment", related_name="knowledge_bases", on_delete=fields.CASCADE
    )
    embedding_model = fields.CharField(max_length=63)
    #: Who may search it, as a policy reference.
    policy = AnyJSONField(default="service")
    #: Characters per chunk, and how many each shares with the one before.
    chunk_size = fields.IntField(default=1200)
    chunk_overlap = fields.IntField(default=150)

    class Meta:
        table = "pb_knowledge_bases"
        unique_together = (("environment", "name"),)
        ordering = ["name"]


class Connection(_Definition):
    """How an agent reaches another service. It names a secret rather than holding one, so promoting it never copies a key."""

    environment = fields.ForeignKeyField(
        "models.Environment", related_name="connections", on_delete=fields.CASCADE
    )
    #: ``web_search``, ``notion`` or ``mcp``.
    kind = fields.CharField(max_length=32)
    #: For ``web_search``: ``provider``. For ``mcp``: ``url`` and ``header`` (default ``Authorization``).
    config = AnyJSONField(default=dict)
    #: The environment secret holding its key. Empty when it needs none.
    secret = fields.CharField(max_length=128, default="")
    enabled = fields.BooleanField(default=True)

    class Meta:
        table = "pb_connections"
        unique_together = (("environment", "name"),)
        ordering = ["name"]


class KnowledgeDocument(Model):
    """One document in a knowledge base. Its text is kept so it can be split and embedded again."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    knowledge_base = fields.CharField(max_length=128, db_index=True)
    title = fields.CharField(max_length=300, default="")
    #: ``text``, ``upload``, ``url`` or ``notion``.
    source = fields.CharField(max_length=16, default="text")
    #: The URL, file name or page id, which is also what makes adding it again a replacement.
    source_ref = fields.CharField(max_length=1000, default="")
    #: ``pending``, ``processing``, ``ready`` or ``failed``.
    status = fields.CharField(max_length=16, default="pending")
    error = fields.CharField(max_length=500, default="")
    content = fields.TextField(default="")
    content_hash = fields.CharField(max_length=64, default="")
    chunks = fields.IntField(default=0)
    #: Set, only this user's searches find it. Empty, everyone allowed to search the base does.
    owner_id = fields.CharField(max_length=128, default="")
    metadata = AnyJSONField(default=dict)
    created_by = fields.CharField(max_length=128, default="")

    class Meta:
        table = "pb_knowledge_documents"
        ordering = ["-id"]


class AgentRun(Model):
    """One run of an agent, kept whole because a run waiting for approval resumes from it, and because Studio shows every step."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, db_index=True)
    agent = fields.CharField(max_length=128, db_index=True)
    thread_id = fields.CharField(max_length=26, db_index=True)
    parent_run_id = fields.CharField(max_length=26, null=True)
    #: ``running``, ``waiting``, ``done``, ``stopped`` (a limit was reached) or ``failed``.
    status = fields.CharField(max_length=16, default="running", db_index=True)
    input = fields.TextField(default="")
    output = fields.TextField(default="")
    error = fields.CharField(max_length=500, default="")
    #: The conversation, as pydantic_ai's messages.
    messages = AnyJSONField(default=list)
    #: How many of them came from earlier runs in the thread: this run's steps start after them.
    thread_messages = fields.IntField(default=0)
    steps = AnyJSONField(default=list)
    #: The tool calls waiting for a decision.
    pending = AnyJSONField(default=list)
    #: Who approved or declined what, by tool call id.
    decisions = AnyJSONField(default=dict)
    #: Whose rules it runs under: their ``auth`` and ``credential``, with no key or token.
    caller = AnyJSONField(default=dict)
    actor = fields.CharField(max_length=128, default="")
    source = fields.CharField(max_length=16, default="api")
    #: It has read something from outside, so writes now wait for approval (see ``ai/agents/tools.py``).
    tainted = fields.BooleanField(default=False)
    step_count = fields.IntField(default=0)
    input_tokens = fields.IntField(default=0)
    output_tokens = fields.IntField(default=0)
    cost = fields.FloatField(default=0.0)
    depth = fields.IntField(default=0)
    finished_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_agent_runs"
        ordering = ["-id"]
