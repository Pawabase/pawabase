"""Embeddings kept in step with the fields they describe.

A ``vector`` field may say ``"embed": {"model": "embed", "from": ["title", "body"]}``. When a record is created, or when any of those
fields changes, the gateway is asked to embed their text and the vector is stored with the record, so search by meaning never falls behind
the data. A vector the caller supplies themselves is kept as given. If the gateway cannot answer, the write is refused with 502 rather than
saved without its vector.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, MutableMapping
from typing import TYPE_CHECKING, Any

from sillo.exceptions import HTTPException

from tablo.engine.store import Filter

if TYPE_CHECKING:
    from tablo.container import Tablo
    from tablo.engine.store import ResourceSpec

SEPARATOR = "\n"


def vector_fields(spec: ResourceSpec) -> list[dict[str, Any]]:
    return [f for f in spec.field_map.values() if f.get("type") == "vector"]


def embedded_fields(spec: ResourceSpec) -> list[dict[str, Any]]:
    return [f for f in vector_fields(spec) if f.get("embed")]


def text_of(field: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    parts = []
    for name in field["embed"]["from"]:
        value = record.get(name)
        if value not in (None, ""):
            parts.append(str(value).strip())
    return SEPARATOR.join(p for p in parts if p)


def refusal(status: int, message: str) -> HTTPException:
    kept = status if status in (400, 404, 413, 422, 429, 503) else 502
    return HTTPException(status_code=kept, detail=f"could not embed this record: {message}")


async def embed_texts(platform: Tablo, env: str, alias: str, texts: list[str], *, source: str = "embed") -> list[list[float]]:
    """Tablo stores and searches vectors. Turning text into a vector is the caller's, or mindr's."""
    raise refusal(422, "send a vector; tablo does not embed text")


def check_width(field: Mapping[str, Any], vector: list[float]) -> None:
    if len(vector) != int(field["dimensions"]):
        raise HTTPException(
            status_code=422,
            detail=(
                f"the model returned {len(vector)} numbers but {field['name']} holds "
                f"{field['dimensions']}; use a model with {field['dimensions']} dimensions or change the field"
            ),
        )


async def fill(
    platform: Tablo,
    env: str,
    spec: ResourceSpec,
    data: MutableMapping[str, Any],
    *,
    existing: Mapping[str, Any] | None = None,
) -> MutableMapping[str, Any]:
    """Keep a vector the caller supplied. Tablo stores vectors; it does not turn text into them."""
    return data


async def backfill(platform: Tablo, env: str, resource: str, *, limit: int = 100) -> dict[str, int]:
    """Embed one batch of records that have no vector yet. Call again while ``embedded`` is above zero."""
    limit = max(1, min(int(limit), 200))
    state = await platform.state(env)
    store = await state.store(resource)
    fields = embedded_fields(store.spec)
    if not fields:
        raise HTTPException(status_code=422, detail=f"{resource} has no vector field with an embed model")
    embedded = skipped = remaining = 0
    for field in fields:
        rows, _ = await store.list(filters=[Filter(field["name"], "is", "null")], limit=limit, count=False)
        jobs = []
        for row in rows:
            text = text_of(field, row)
            if text:
                jobs.append((row[store.spec.primary_key], text))
            else:
                skipped += 1
        if jobs:
            vectors = await embed_texts(
                platform, env, field["embed"]["model"], [t for _, t in jobs], source="backfill"
            )
            for (record_id, _), vector in zip(jobs, vectors, strict=True):
                check_width(field, vector)
                await store.update(record_id, {field["name"]: vector})
            embedded += len(jobs)
        _, left = await store.list(filters=[Filter(field["name"], "is", "null")], limit=1, count=True)
        remaining += int(left or 0)
    return {"embedded": embedded, "skipped_empty": skipped, "remaining": remaining}


def strip(
    rows: Iterable[MutableMapping[str, Any]], spec: ResourceSpec, keep: Iterable[str] = ()
) -> None:
    """Drop vector fields from rows: a record's thousand numbers are for searching, not for reading, unless asked for."""
    drop = {f["name"] for f in vector_fields(spec)} - set(keep)
    if not drop:
        return
    for row in rows:
        for name in drop:
            row.pop(name, None)
