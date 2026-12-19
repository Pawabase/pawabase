"""Knowledge bases: documents split into chunks and embedded into ``pb_knowledge_chunks`` in mindr's own database (pgvector).

A search asks twice, once by meaning and once by words, and merges the two: meaning finds the paraphrase, words find the exact
part number.
"""

from __future__ import annotations

import hashlib
from typing import Any

from tortoise import connections as databases

from mindr.connections import reach as connections
from mindr.gateway.embedding import embed_texts
from mindr.knowledge.documents import split_text
from mindr.knowledge.models import KnowledgeBase, KnowledgeDocument

MAX_TEXT = 2_000_000
EMBED_BATCH = 64
#: How much the two rankings are smoothed when merged (reciprocal rank fusion's usual constant).
RRF_K = 60
INGEST = "knowledge.ingest"
#: The chunks of every base. ``embedding`` has no fixed width: each base's model decides it, and searches stay within one base.
SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS pb_knowledge_chunks (
    id BIGSERIAL PRIMARY KEY,
    env VARCHAR(63) NOT NULL,
    knowledge_base VARCHAR(128) NOT NULL,
    document_id VARCHAR(26) NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    position INT NOT NULL DEFAULT 0,
    owner_id VARCHAR(128) NOT NULL DEFAULT '',
    embedding vector NOT NULL
);
CREATE INDEX IF NOT EXISTS pb_knowledge_chunks_base ON pb_knowledge_chunks (env, knowledge_base);
CREATE INDEX IF NOT EXISTS pb_knowledge_chunks_document ON pb_knowledge_chunks (document_id);
"""


class KnowledgeError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


async def find(state: Any, name: str) -> KnowledgeBase:
    base = await KnowledgeBase.get_or_none(env=state.env_name, name=name)
    if base is None:
        raise KnowledgeError(404, f"no knowledge base {name!r}")
    return base


async def prepare(platform: Any) -> None:
    """The chunks' table and the vector extension, made when mindr starts."""
    await _db().execute_script(SCHEMA)


def _db() -> Any:
    return databases.get("default")


def _vector(values: list[float]) -> str:
    return "[" + ",".join(repr(float(v)) for v in values) + "]"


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
        INGEST,
        env=env,
        target=f"{base.name}/{document.id}",
        source="knowledge",
        document=document.id,
    )
    return document


async def _clear(document_id: str) -> None:
    await _db().execute_query("DELETE FROM pb_knowledge_chunks WHERE document_id = $1", [document_id])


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
        await _clear(document.id)
        for position, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True)):
            await _db().execute_query(
                "INSERT INTO pb_knowledge_chunks (env, knowledge_base, document_id, title, content, position, owner_id, embedding)"
                " VALUES ($1, $2, $3, $4, $5, $6, $7, $8::vector)",
                [env, base.name, document.id, document.title, chunk, position, document.owner_id, _vector(vector)],
            )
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


async def delete_document(platform: Any, env: str, base: KnowledgeBase, document: KnowledgeDocument) -> None:
    await _clear(document.id)
    await document.delete()


async def forget_base(platform: Any, env: str, base: KnowledgeBase) -> None:
    """Everything a knowledge base left behind: its documents and their chunks."""
    await KnowledgeDocument.filter(env=env, knowledge_base=base.name).delete()
    await _db().execute_query("DELETE FROM pb_knowledge_chunks WHERE env = $1 AND knowledge_base = $2", [env, base.name])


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
    (vector,) = await embed_texts(platform, env, base.embedding_model, [query], source="query")
    wide = limit * 4
    # In the query, not afterwards: someone else's private documents can't crowd out this caller's results.
    where, args = "env = $1 AND knowledge_base = $2", [env, base.name]
    if owner is not None:
        where += " AND owner_id IN ('', $3)"
        args.append(owner)
    n = len(args)
    columns = "id, document_id, title, content, position"
    _, by_meaning = await _db().execute_query(
        f"SELECT {columns}, embedding <=> ${n + 1}::vector AS distance FROM pb_knowledge_chunks WHERE {where}"
        f" AND vector_dims(embedding) = {len(vector)} ORDER BY distance LIMIT {wide}",
        [*args, _vector(vector)],
    )
    _, by_words = await _db().execute_query(
        f"SELECT {columns} FROM pb_knowledge_chunks WHERE {where} AND to_tsvector('simple', title || ' ' || content)"
        f" @@ plainto_tsquery('simple', ${n + 1}) ORDER BY ts_rank(to_tsvector('simple', title || ' ' || content),"
        f" plainto_tsquery('simple', ${n + 1})) DESC LIMIT {wide}",
        [*args, query],
    )
    merged: dict[str, dict[str, Any]] = {}
    for rows in (by_meaning, by_words):
        for rank, row in enumerate(rows):
            row = dict(row)
            key = str(row["id"])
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
    await state.unlock(connection)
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
