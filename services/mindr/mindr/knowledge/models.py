"""Knowledge bases and their documents. The chunks and vectors are in ``pb_knowledge_chunks`` (see ``service.py``)."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from mindr.platform.definition import _Definition
from mindr.platform.fields import AnyJSONField, ulid_pk

#: Marks the tables that held knowledge bases on the old server.
KNOWLEDGE_TAG = "knowledge"


class KnowledgeBase(_Definition):
    """Documents an agent can search. Their chunks live in a table of the environment's own database, so they are its data."""

    env = fields.CharField(max_length=63, db_index=True)
    embedding_model = fields.CharField(max_length=63)
    #: Who may search it, as a policy reference.
    policy = AnyJSONField(default="service")
    #: Characters per chunk, and how many each shares with the one before.
    chunk_size = fields.IntField(default=1200)
    chunk_overlap = fields.IntField(default=150)

    class Meta:
        table = "pb_knowledge_bases"
        unique_together = (("env", "name"),)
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
