"""Embeddings kept in step with the fields they describe.

A ``vector`` field may say ``"embed": {"model": "embed", "from": ["title", "body"]}``. When a record is created, or when any of those
fields changes, the gateway is asked to embed their text and the vector is stored with the record, so search by meaning never falls behind
the data. A vector the caller supplies themselves is kept as given. If the gateway cannot answer, the write is refused with 502 rather than
saved without its vector.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, MutableMapping
from typing import Any

from sillo.exceptions import HTTPException

from mindr.gateway.gateway import GatewayError
from mindr.gateway.providers import ProviderError

SEPARATOR = "\n"


def vector_fields(spec: Any) -> list[dict[str, Any]]:
    return [f for f in spec.field_map.values() if f.get("type") == "vector"]


def embedded_fields(spec: Any) -> list[dict[str, Any]]:
    return [f for f in vector_fields(spec) if f.get("embed")]


def text_of(field: Mapping[str, Any], record: Mapping[str, Any]) -> str:
    parts = []
    for name in field["embed"]["from"]:
        value = record.get(name)
        if value not in (None, ""):
            parts.append(str(value).strip())
    return SEPARATOR.join(p for p in parts if p)


def refusal(error: GatewayError | ProviderError) -> HTTPException:
    status = error.status if error.status in (400, 404, 413, 422, 429, 503) else 502
    return HTTPException(status_code=status, detail=f"could not embed this record: {error.message}")


async def embed_texts(
    platform: Any, env: str, alias: str, texts: list[str], *, source: str = "embed"
) -> list[list[float]]:
    try:
        vectors, _ = await platform.ai.embed(env, alias, texts, actor=source, source=source)
    except (GatewayError, ProviderError) as error:
        raise refusal(error) from error
    return vectors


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
    platform: Any,
    env: str,
    spec: Any,
    data: MutableMapping[str, Any],
    *,
    existing: Mapping[str, Any] | None = None,
) -> MutableMapping[str, Any]:
    """Add the vectors a write is missing. On an update, only fields whose source text changed are re-embedded."""
    pending: dict[str, list[dict[str, Any]]] = {}
    texts: dict[str, str] = {}
    merged = {**(existing or {}), **data}
    for field in embedded_fields(spec):
        name = field["name"]
        if data.get(name) is not None:
            continue  # supplied by the caller
        sources = field["embed"]["from"]
        if existing is not None and not any(s in data for s in sources):
            continue
        text = text_of(field, merged)
        if not text:
            if existing is not None:
                data[name] = None  # nothing left to describe
            continue
        texts[name] = text
        pending.setdefault(field["embed"]["model"], []).append(field)
    for alias, fields in pending.items():
        vectors = await embed_texts(platform, env, alias, [texts[f["name"]] for f in fields])
        for field, vector in zip(fields, vectors, strict=True):
            check_width(field, vector)
            data[field["name"]] = vector
    return data


def strip(
    rows: Iterable[MutableMapping[str, Any]], spec: Any, keep: Iterable[str] = ()
) -> None:
    """Drop vector fields from rows: a record's thousand numbers are for searching, not for reading, unless asked for."""
    drop = {f["name"] for f in vector_fields(spec)} - set(keep)
    if not drop:
        return
    for row in rows:
        for name in drop:
            row.pop(name, None)
