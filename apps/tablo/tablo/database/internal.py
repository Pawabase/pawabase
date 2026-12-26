"""``/internal/v1/sql`` and ``/internal/v1/search``: what the other services of the instance run on the data."""

from __future__ import annotations

from typing import Any

from gatekit import PawabaseError
from pydantic import BaseModel, Field, model_validator
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from tablo.capture import cdc
from tablo.container import Tablo
from tablo.database.console import fetch_read_only, run_within, validate_statement
from tablo.engine import embedding
from tablo.engine.inspect import is_read_only, removes_data
from tablo.engine.isolation import developer_source
from tablo.engine.sql import SqlError, decode_value
from tablo.engine.store import Filter, parse_filters
from tablo.engine.vectors import MAX_RESULTS, check_field
from tablo.platform import quotas
from tablo.platform.http import SERVICE
from tablo.rest.changes import after_write, resource_tag
from tablo.structure import ddl


class SqlBody(BaseModel):
    sql: str = Field(min_length=1, max_length=100_000)
    params: list[Any] = Field(default_factory=list)
    #: Off, only a read runs, in a transaction the database itself holds read-only.
    write: bool = False


class SearchBody(BaseModel):
    resource: str
    query: str | None = Field(default=None, max_length=8000)
    vector: list[float] | None = Field(default=None, max_length=16_000)
    field: str | None = None
    limit: int = Field(default=10, ge=1, le=MAX_RESULTS)
    #: ``{"column": value}`` or ``{"column": "op.value"}``, as ``filter[column]`` on the data API.
    filter: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _one_query(self) -> SearchBody:
        if (self.query is None) == (self.vector is None):
            raise ValueError("send either query or vector")
        return self


class TransactionBody(BaseModel):
    operations: list[dict[str, Any]] = Field(default_factory=list)
    actor: str | None = None


class InvalidateBody(BaseModel):
    tags: list[str] = Field(default_factory=list)


def _filters(given: dict[str, Any], spec: Any) -> list[Filter]:
    text = {f"filter[{name}]": value for name, value in given.items() if isinstance(value, str)}
    return parse_filters(text, spec) + [Filter(name, "eq", value) for name, value in given.items() if not isinstance(value, str)]


def register(r: Router, tablo: Tablo) -> None:
    @r.post("/sql", auth=SERVICE, tags=["internal"], request_model=SqlBody, summary="Run one SQL statement")
    async def sql(ctx: HttpContext, payload: SqlBody):
        state = await tablo.state()
        source = await state.source()
        validate_statement(payload.sql, source.dialect)
        reads = is_read_only(payload.sql, source.dialect)
        confined = await developer_source(tablo, state, read_only=reads)
        if reads:
            work = fetch_read_only(confined, payload.sql, payload.params)
        elif not payload.write:
            raise HTTPException(status_code=400, detail="this statement writes; send write: true to run it")
        else:
            if not removes_data(payload.sql, source.dialect):
                await quotas.check_database(state)
            work = _write(confined, payload.sql, payload.params)
        try:
            found = await run_within(confined, work, tablo.settings.query_timeout)
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="the query timed out") from exc
        except Exception as exc:  # noqa: BLE001 - the database's own words are the answer
            raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}") from exc
        if isinstance(found, tuple):
            count, found = found
            await tablo.cache_invalidate(state, [resource_tag(name) for name in state.specs])
            if await ddl.advise(source, state.specs, payload.sql):
                await cdc.apply(tablo)
        else:
            count = len(found)
        kinds = await _documents(confined, payload.sql, found)
        rows = [{name: decode_value(kinds.get(name), value) for name, value in dict(row).items()} for row in found]
        return {"columns": list(rows[0]) if rows else [], "rows": rows, "row_count": count}

    @r.post("/search", auth=SERVICE, tags=["internal"], request_model=SearchBody, summary="Search a resource by text or by vector")
    async def search(ctx: HttpContext, payload: SearchBody):
        """A vector, or text for a resource with an embedding field, is searched by meaning; other text by the resource's search fields.
        ``score`` is higher for a better match: 1 minus the cosine distance, or, for a text search, falling with the rank."""
        state = await tablo.state()
        store = await state.store(payload.resource)
        spec = store.spec
        vector = payload.vector
        try:
            filters = _filters(payload.filter, spec)
            fields = [f for f in embedding.vector_fields(spec) if f.get("embed")]
            if vector is None and (fields or payload.field):
                column = check_field(spec, payload.field or fields[0]["name"])
                if not column.get("embed"):
                    raise SqlError(f"{column['name']} has no embed model to turn text into a vector; send a vector")
                (vector,) = await embedding.embed_texts(tablo, column["embed"]["model"], [payload.query], source="query")
                embedding.check_width(column, vector)
                near = column["name"]
            else:
                near = payload.field
            if vector is not None:
                rows, _ = await store.list(filters=filters, limit=payload.limit, count=False, near={"field": near, "vector": vector, "metric": "cosine"})
                scores = [1 - row.pop("distance") for row in rows]
            else:
                settings = ((state.resources[payload.resource].operations or {}).get("list") or {}).get("search") or {}
                if not settings.get("fields"):
                    raise SqlError(f"{payload.resource} does not support search; set operations.list.search.fields")
                rows, _ = await store.list(filters=filters, limit=payload.limit, count=False, search=payload.query, search_fields=settings["fields"])
                scores = [1 / (1 + rank) for rank in range(len(rows))]
        except SqlError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        embedding.strip(rows, spec)
        return {"data": [{"record": row, "score": score} for row, score in zip(rows, scores, strict=True)]}

    @r.post("/transaction", auth=SERVICE, tags=["internal"], request_model=TransactionBody, summary="Writes that happen together or not at all")
    async def transaction(ctx: HttpContext, payload: TransactionBody):
        state = await tablo.state()
        source = await state.source()
        results: list[Any] = []
        announced: list[tuple[str, str, dict[str, Any]]] = []
        try:
            async with source.transaction() as client:
                for item in payload.operations:
                    kind, name = item.get("op"), item.get("resource")
                    if kind not in ("create", "update", "delete", "increment") or not name:
                        raise HTTPException(status_code=422, detail="each operation needs op and resource")
                    store = await state.store(name)
                    if kind == "create":
                        record = await store.create(item.get("data") or {}, client=client)
                        announced.append((name, "created", record))
                        results.append(record)
                    elif kind == "update":
                        record = await store.update(item.get("id"), item.get("data") or {}, client=client)
                        if record is None:
                            raise HTTPException(status_code=404, detail="no such record")
                        announced.append((name, "updated", record))
                        results.append(record)
                    elif kind == "increment":
                        record = await store.increment(item.get("id"), item.get("data") or {}, client=client)
                        if record is None:
                            raise HTTPException(status_code=404, detail="no such record")
                        announced.append((name, "updated", record))
                        results.append(record)
                    else:
                        gone = await store.get(item.get("id"), client=client)
                        if gone is None or not await store.delete(item.get("id"), client=client):
                            raise HTTPException(status_code=404, detail="no such record")
                        announced.append((name, "deleted", gone))
                        results.append({"id": item.get("id"), "deleted": True})
        except HTTPException:
            raise
        except (SqlError, PawabaseError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        for name, change, record in announced:
            await after_write(tablo, state, name, change, record, actor=payload.actor)
        return {"results": results}

    @r.get("/cache/stats", auth=SERVICE, tags=["internal"], summary="How the response cache is doing")
    async def cache_stats(ctx: HttpContext):
        stats = getattr(tablo.cache, "stats", None)
        found = stats() if callable(stats) else {}
        return {"backend": type(tablo.cache).__name__, **(found if isinstance(found, dict) else {"stats": found})}

    @r.post("/cache/invalidate", auth=SERVICE, tags=["internal"], request_model=InvalidateBody, summary="Drop cached reads")
    async def cache_invalidate(ctx: HttpContext, payload: InvalidateBody):
        state = await tablo.state()
        removed = await tablo.cache_invalidate(state, payload.tags)
        return {"removed": removed}


async def _documents(source: Any, sql: str, rows: list[Any]) -> dict[str, dict[str, str]]:
    """Which columns hold JSON, so they are given back as lists and objects. The driver gives them as text; the statement knows their types."""
    if source.dialect != "postgres" or not any(isinstance(value, str) and value[:1] in "{[" for row in rows for value in dict(row).values()):
        return {}
    async with source.transaction() as transaction:
        columns = (await transaction._connection.prepare(sql)).get_attributes()
    return {column.name: {"type": "json"} for column in columns if column.type.name in ("json", "jsonb")}


async def _write(source: Any, sql: str, params: list[Any]) -> tuple[int, list[Any]]:
    """Run a write: how many rows it touched, and those it returned (``RETURNING``)."""
    async with source.transaction() as transaction:
        count, rows = await transaction.execute_query(sql, params)
    return int(count or 0), list(rows or [])
