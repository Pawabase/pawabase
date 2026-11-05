"""Knowledge bases: documents split into chunks and embedded into a table of the environment's own database.

The table is an ordinary (non-public) resource, so it migrates, promotes and backs up with everything else. A search asks
twice, once by meaning and once by words, and merges the two: meaning finds the paraphrase, words find the exact part number.
"""

from __future__ import annotations

import hashlib
from typing import Any

from pawabase_server.ai.agents import connections
from pawabase_server.ai.agents.documents import split_text
from pawabase_server.ai.embedding import embed_texts
from pawabase_server.automation.jobs.agents import IngestDocumentJob
from pawabase_server.data import schema as table_schema
from pawabase_server.data.store import Filter, ResourceSpec
from pawabase_server.db.models import Environment, KnowledgeBase, KnowledgeDocument, Resource
from pawabase_server.db.models.agents import KNOWLEDGE_TAG
from pawabase_server.environments.state import bump

MAX_TEXT = 2_000_000
EMBED_BATCH = 64
#: How much the two rankings are smoothed when merged (reciprocal rank fusion's usual constant).
RRF_K = 60
HNSW_MAX_DIMENSIONS = 2000


class KnowledgeError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def table_name(base: str) -> str:
    return f"kb_{base}".replace("-", "_")


async def find(state: Any, name: str) -> KnowledgeBase:
    base = await KnowledgeBase.get_or_none(environment_id=state.environment.id, name=name)
    if base is None:
        raise KnowledgeError(404, f"no knowledge base {name!r}")
    return base


async def _dimensions(platform: Any, env: str, alias: str) -> int:
    vectors, _ = await platform.ai.embed(
        env, alias, ["How long is a vector from this model?"], source="backfill"
    )
    return len(vectors[0])


async def store_of(platform: Any, env: str, base: KnowledgeBase) -> Any:
    """The table behind a knowledge base, made the first time it's needed."""
    name = table_name(base.name)
    state = await platform.state(env)
    if name not in state.specs:
        environment = await Environment.get(name=env)
        dimensions = await _dimensions(platform, env, base.embedding_model)
        resource = await Resource.get_or_none(environment=environment, name=name)
        if resource is None:
            resource = await Resource.create(
                environment=environment,
                name=name,
                table=name,
                description=f"The chunks of the {base.name} knowledge base.",
                fields_=[
                    {"name": "document_id", "type": "string", "required": True, "indexed": True},
                    {"name": "title", "type": "string"},
                    {"name": "content", "type": "text", "required": True},
                    {"name": "position", "type": "integer"},
                    {"name": "owner_id", "type": "string"},
                    {
                        "name": "embedding",
                        "type": "vector",
                        "dimensions": dimensions,
                        "embed": {"model": base.embedding_model, "from": ["content"]},
                    },
                ],
                operations={},
                indexes=[
                    {
                        "name": "by_meaning",
                        "columns": ["embedding"],
                        "method": "hnsw",
                        "metric": "cosine",
                    }
                ]
                if dimensions <= HNSW_MAX_DIMENSIONS
                else [],
                tags=[KNOWLEDGE_TAG],
                events=False,
            )
        await table_schema.apply_safe(
            env,
            await state.source(),
            ResourceSpec.from_model(resource),
            actor="knowledge",
            origin="knowledge",
        )
        await bump(environment.id)
        platform.envs.forget(env)
        state = await platform.state(env)
    return await state.store(name)


async def add_document(
    platform: Any,
    env: str,
    base: KnowledgeBase,
    *,
    text: str,
    title: str = "",
    source: str = "text",
    source_ref: str = "",
    owner_id: str = "",
    metadata: dict[str, Any] | None = None,
    created_by: str = "",
) -> KnowledgeDocument:
    """Record a document and queue its embedding. Adding the same source again replaces it, and unchanged text costs nothing."""
    text = (text or "").strip()
    if not text:
        raise KnowledgeError(422, "this document has no text")
    if len(text) > MAX_TEXT:
        raise KnowledgeError(413, f"a document can hold at most {MAX_TEXT:,} characters of text")
    digest = hashlib.sha256(text.encode()).hexdigest()
    document = None
    if source_ref:
        document = await KnowledgeDocument.get_or_none(
            env=env, knowledge_base=base.name, source_ref=source_ref, owner_id=owner_id
        )
    if document is not None and document.content_hash == digest and document.status == "ready":
        return document
    values = {
        "title": (title or source_ref or "Untitled")[:300], "source": source, "status": "pending", "error": "",
        "content": text, "content_hash": digest, "metadata": metadata or {},
    }  # fmt: skip
    if document is None:
        document = await KnowledgeDocument.create(
            env=env,
            knowledge_base=base.name,
            source_ref=source_ref[:1000],
            owner_id=owner_id,
            created_by=created_by[:128],
            **values,
        )
    else:
        await document.update_from_dict(values)
        await document.save()
    await platform.dispatch(
        IngestDocumentJob,
        env=env,
        target=f"{base.name}/{document.id}",
        source="knowledge",
        document=document.id,
    )
    return document


async def _clear(store: Any, document_id: str) -> None:
    while True:
        rows, _ = await store.list(
            filters=[Filter("document_id", "eq", document_id)], limit=200, count=False
        )
        if not rows:
            return
        for row in rows:
            await store.delete(row[store.spec.primary_key])


async def ingest(platform: Any, env: str, document_id: str) -> KnowledgeDocument | None:
    """Split a document and embed it. A failure is recorded on the document for whoever is looking at it, and raised so the job can retry."""
    document = await KnowledgeDocument.get_or_none(id=document_id, env=env)
    if document is None:
        return None
    state = await platform.state(env)
    base = await find(state, document.knowledge_base)
    document.status, document.error = "processing", ""
    await document.save(update_fields=["status", "error"])
    try:
        store = await store_of(platform, env, base)
        chunks = split_text(document.content, size=base.chunk_size, overlap=base.chunk_overlap)
        vectors: list[list[float]] = []
        for start in range(0, len(chunks), EMBED_BATCH):
            vectors += await embed_texts(
                platform,
                env,
                base.embedding_model,
                chunks[start : start + EMBED_BATCH],
                source="backfill",
            )
        # Only once everything is embedded does the old text go, so a failed retry leaves it searchable.
        await _clear(store, document.id)
        for position, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True)):
            await store.create({
                "document_id": document.id, "title": document.title, "content": chunk,
                "position": position, "owner_id": document.owner_id, "embedding": vector,
            })  # fmt: skip
    except Exception as error:
        document.status, document.error = (
            "failed",
            str(getattr(error, "message", "") or getattr(error, "detail", "") or error)[:500],
        )
        await document.save(update_fields=["status", "error"])
        raise
    document.status, document.chunks = "ready", len(chunks)
    await document.save(update_fields=["status", "chunks"])
    return document


async def delete_document(
    platform: Any, env: str, base: KnowledgeBase, document: KnowledgeDocument
) -> None:
    await _clear(await store_of(platform, env, base), document.id)
    await document.delete()


async def forget_base(platform: Any, env: str, base: KnowledgeBase) -> None:
    """Everything a knowledge base left behind: its documents, its table and the table's definition."""
    state = await platform.state(env)
    name = table_name(base.name)
    await KnowledgeDocument.filter(env=env, knowledge_base=base.name).delete()
    resource = state.resources.get(name)
    if resource is not None:
        store = await state.store(name)
        await store.source.execute(f'DROP TABLE IF EXISTS "{store.spec.table}"')
        await resource.delete()
        await bump(state.environment.id)
        platform.envs.forget(env)


async def search(
    platform: Any,
    env: str,
    base: KnowledgeBase,
    query: str,
    *,
    limit: int = 5,
    owner: str | None = None,
) -> list[dict[str, Any]]:
    """The chunks that best answer *query*. With *owner*, documents kept private to someone else are left out, and with none, nothing is."""
    query = (query or "").strip()
    if not query:
        raise KnowledgeError(422, "search for something")
    limit = max(1, min(int(limit), 20))
    store = await store_of(platform, env, base)
    (vector,) = await embed_texts(platform, env, base.embedding_model, [query], source="query")
    wide = limit * 4
    # In the query, not afterwards: someone else's private documents can't crowd out this caller's results.
    visible = [Filter("owner_id", "in", ["", owner])] if owner is not None else []
    by_meaning, _ = await store.list(
        filters=visible,
        limit=wide,
        count=False,
        near={"field": "embedding", "vector": vector, "metric": "cosine"},
    )
    by_words, _ = await store.list(
        filters=visible, limit=wide, count=False, search=query, search_fields=("title", "content")
    )
    merged: dict[str, dict[str, Any]] = {}
    for rows in (by_meaning, by_words):
        for rank, row in enumerate(rows):
            key = str(row[store.spec.primary_key])
            entry = merged.setdefault(key, {"row": row, "score": 0.0})
            entry["score"] += 1 / (RRF_K + rank + 1)
            if row.get("distance") is not None:
                entry["row"] = {**entry["row"], "distance": row["distance"]}
    best = sorted(merged.values(), key=lambda item: item["score"], reverse=True)[:limit]
    documents = {
        d.id: d
        for d in await KnowledgeDocument.filter(
            env=env, id__in=[e["row"]["document_id"] for e in best]
        )
    }
    out = []
    for entry in best:
        row = entry["row"]
        document = documents.get(row["document_id"])
        out.append({
            "text": row["content"],
            "title": row.get("title") or "",
            "document_id": row["document_id"],
            "position": row.get("position"),
            "source": (document.source_ref or document.title) if document else "",
            "origin": document.source if document else "",
            "score": round(entry["score"], 5),
        })  # fmt: skip
    return out


async def sync_notion(
    platform: Any,
    env: str,
    base: KnowledgeBase,
    connection: Any,
    *,
    limit: int = 100,
    created_by: str = "",
) -> dict[str, int]:
    """Bring in the Notion pages the integration can see. A page that hasn't changed since last time isn't read again."""
    state = await platform.state(env)
    pages = await connections.notion_search(platform, state, connection, "", limit)
    added = skipped = failed = 0
    for page in pages:
        known = await KnowledgeDocument.get_or_none(
            env=env, knowledge_base=base.name, source_ref=page["id"], owner_id=""
        )
        if (
            known is not None
            and (known.metadata or {}).get("last_edited") == page["last_edited"]
            and known.status == "ready"
        ):
            skipped += 1
            continue
        try:
            text = await connections.notion_read(platform, state, connection, page["id"])
            if not text.strip():
                skipped += 1
                continue
            await add_document(
                platform, env, base, text=text, title=page["title"], source="notion", source_ref=page["id"],
                metadata={"url": page["url"], "last_edited": page["last_edited"]}, created_by=created_by,
            )  # fmt: skip
            added += 1
        except connections.ToolFailure:
            failed += 1
    return {"pages": len(pages), "added": added, "unchanged": skipped, "failed": failed}
