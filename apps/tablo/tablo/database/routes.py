"""Operating on an environment's data from Studio.

Resource schema migration, record browsing and editing, and a database console.
Studio acts with service rights. Every write still goes through the same
side effects as the public API (cache invalidation, events, realtime).
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from tablo.capture import cdc
from tablo.container import Tablo
from tablo.database.console import (
    fetch_read_only,
    run_within,
    validate_statement,
)
from tablo.database.models import SavedQuery
from tablo.definitions.fields import compile_model
from tablo.engine import inspect as db_inspect
from tablo.engine.inspect import is_read_only, removes_data
from tablo.engine.isolation import developer_source
from tablo.engine.search import raw_search
from tablo.engine.sql import PARKED, SqlError, check_identifier, decode_value, drop_table_sql, qualified, quote
from tablo.engine.store import parse_filters, parse_sort
from tablo.platform import quotas
from tablo.platform.http import MANAGE, actor, audit, dump, restoring
from tablo.rest.changes import after_write, resource_tag
from tablo.rest.docs.environment import environment_document
from tablo.structure import ddl, schema


class QueryBody(BaseModel):
    sql: str = Field(min_length=1, max_length=100_000)
    params: list[Any] = Field(default_factory=list)
    allow_write: bool = False


class SavedQueryBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    sql: str = Field(min_length=1, max_length=100_000)


class ImportBody(BaseModel):
    rows: list[dict[str, Any]] = Field(min_length=1, max_length=2000)
    #: ``insert`` always adds; ``upsert`` updates the row whose key is given, and adds the rest.
    mode: Literal["insert", "upsert"] = "insert"
    #: Check every row and say what would happen, writing nothing.
    dry_run: bool = False
    #: Run the resource's events, flows and realtime messages for each row. A bulk import usually should not.
    emit_events: bool = False


EXPORT_DEFAULT = 50_000
EXPORT_MAX = 200_000


def _problems(error: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(str(part) for part in item['loc']) or 'row'}: {item['msg']}"
        for item in error.errors()
    )


def register(r: Router, platform: Tablo) -> None:
    base = ""

    @r.post(
        f"{base}/resources/{{name}}/migrate",
        auth=MANAGE,
        tags=["resources"],
        summary="Create the resource's table, or add what the definition gained",
    )
    async def migrate(ctx: HttpContext, name: str):
        state = await platform.state()
        store = await state.store(name)
        try:
            statements = await schema.apply_safe(
                store.source, store.spec, actor=actor(ctx), origin="studio"
            )
        except SqlError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await audit(
            ctx,
            "resource.migrated",
            target=name,
            details={"statements": statements},
        )
        # The table may have just appeared or gained columns; capture triggers read them, so they are laid down again.
        await cdc.apply(platform)
        return {"resource": name, "table": store.spec.table, "statements": statements}

    @r.get(
        f"{base}/resources/{{name}}/records",
        auth=MANAGE,
        tags=["resources"],
        summary="Browse records",
    )
    async def browse(ctx: HttpContext, name: str):
        state = await platform.state()
        store = await state.store(name)
        q = ctx.query_params
        page = max(1, int(q.get("page", 1)))
        per_page = max(1, min(int(q.get("per_page", 50)), 200))
        resource = state.resources[name]
        search = ((resource.operations or {}).get("list") or {}).get("search") or {}
        try:
            rows, total = await store.list(
                filters=parse_filters(q, store.spec),
                sort=parse_sort(q.get("sort"), store.spec),
                search=q.get("q"),
                search_fields=search.get("fields") or [],
                limit=per_page,
                offset=(page - 1) * per_page,
            )
        except SqlError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"data": rows, "page": page, "per_page": per_page, "total": total}

    @r.get(
        f"{base}/resources/{{name}}/export",
        auth=MANAGE,
        tags=["resources"],
        summary="Every record of a resource, for a file download",
    )
    async def export_records(ctx: HttpContext, name: str):
        state = await platform.state()
        store = await state.store(name)
        limit = max(1, min(int(ctx.query_params.get("limit", EXPORT_DEFAULT)), EXPORT_MAX))
        rows: list[dict[str, Any]] = []
        total = 0
        try:
            while len(rows) < limit:
                batch, total = await store.list(
                    filters=[],
                    sort=parse_sort(None, store.spec),
                    limit=min(500, limit - len(rows)),
                    offset=len(rows),
                )
                if not batch:
                    break
                rows.extend(batch)
        except SqlError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "resource": name,
            "columns": store.spec.columns,
            "data": rows,
            "total": total,
            "truncated": total > len(rows),
        }

    @r.post(
        f"{base}/resources/{{name}}/import",
        auth=MANAGE,
        tags=["resources"],
        request_model=ImportBody,
        summary="Add or update records from parsed rows",
    )
    async def import_records(ctx: HttpContext, name: str, payload: ImportBody):
        state = await platform.state()
        await quotas.check_database(state)
        store = await state.store(name)
        as_given = restoring(ctx)
        model = compile_model(
            f"{name}Import", store.spec.fields, mode="create", registry=state.compiled_schemas
        )
        key_name = store.spec.primary_key
        report: dict[str, Any] = {"created": 0, "updated": 0, "failed": 0, "errors": [], "rows": []}

        def fail(index: int, why: str) -> None:
            report["failed"] += 1
            if len(report["errors"]) < 100:
                report["errors"].append({"row": index + 1, "error": why})

        for index, raw in enumerate(payload.rows):
            row = dict(raw) if as_given else {k: v for k, v in raw.items() if v is not None}
            key = row.get(key_name)
            existing = None
            if payload.mode == "upsert" and key is not None:
                try:
                    existing = await store.get(key)
                except SqlError:
                    existing = None
            data = row
            if not as_given:
                try:
                    checked = model.model_validate({k: v for k, v in row.items() if k != key_name})
                except ValidationError as exc:
                    # An update only has to be valid for what it sets, so only required fields of a new row can fail it.
                    if existing is None:
                        fail(index, _problems(exc))
                        continue
                    checked = None
                if checked is not None:
                    full = checked.model_dump(mode="json")
                    data = {
                        k: v for k, v in full.items() if k in checked.model_fields_set or v is not None
                    }
                    if key is not None:
                        data[key_name] = key
            if existing is not None:
                data = {k: v for k, v in data.items() if k != key_name}
            change = "updated" if existing is not None else "created"
            if payload.dry_run:
                report[change] += 1
                continue
            try:
                record = (
                    await store.update(existing[key_name], data, as_given=as_given)
                    if existing is not None
                    else await store.create(data, as_given=as_given)
                )
            except SqlError as exc:
                fail(index, str(exc))
                continue
            except Exception as exc:  # a database constraint, a duplicate key
                fail(index, str(exc).splitlines()[0][:300])
                continue
            report[change] += 1
            if payload.emit_events and not as_given and record is not None:
                await after_write(platform, state, name, change, record, actor=actor(ctx))
        if not payload.dry_run and (report["created"] or report["updated"]):
            if not payload.emit_events:
                await platform.cache_invalidate(state, [resource_tag(name)])
            await audit(
                ctx,
                "resource.imported",
                    target=name,
                details={
                    "created": report["created"],
                    "updated": report["updated"],
                    "failed": report["failed"],
                },
            )
        report["dry_run"] = payload.dry_run
        report.pop("rows")
        return report

    @r.post(
        f"{base}/resources/{{name}}/records",
        auth=MANAGE,
        tags=["resources"],
        summary="Insert a record",
    )
    async def insert(ctx: HttpContext, name: str):
        state = await platform.state()
        await quotas.check_database(state)
        store = await state.store(name)
        data = await ctx.json
        try:
            record = await store.create(data or {})
        except SqlError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        await after_write(platform, state, name, "created", record, actor=actor(ctx))
        return created(record)

    @r.patch(
        f"{base}/resources/{{name}}/records/{{record_id}}",
        auth=MANAGE,
        tags=["resources"],
        summary="Update a record",
    )
    async def modify(ctx: HttpContext, name: str, record_id: str):
        state = await platform.state()
        store = await state.store(name)
        key: Any = (
            int(record_id) if store.spec.id_type == "integer" and record_id.isdigit() else record_id
        )
        try:
            record = await store.update(key, await ctx.json or {})
        except SqlError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if record is None:
            raise HTTPException(status_code=404, detail="no such record")
        await after_write(platform, state, name, "updated", record, actor=actor(ctx))
        return record

    @r.delete(
        f"{base}/resources/{{name}}/records/{{record_id}}",
        auth=MANAGE,
        tags=["resources"],
        summary="Delete a record",
    )
    async def remove(ctx: HttpContext, name: str, record_id: str):
        state = await platform.state()
        store = await state.store(name)
        key: Any = (
            int(record_id) if store.spec.id_type == "integer" and record_id.isdigit() else record_id
        )
        existing = await store.get(key)
        if existing is None:
            raise HTTPException(status_code=404, detail="no such record")
        await store.delete(key)
        await after_write(platform, state, name, "deleted", existing, actor=actor(ctx))
        return no_content()

    @r.get(
        f"{base}/openapi",
        auth=MANAGE,
        tags=["resources"],
        summary="The compiled OpenAPI document",
    )
    async def environment_openapi(ctx: HttpContext):
        # Studio reads the docs whether or not ``public_docs`` publishes them
        # at /docs/v1; that setting only decides what anonymous callers see.
        version = ctx.query_params.get("version", "v1")
        state = await platform.state_for_version(version)
        return environment_document(await state.compiled(), state, f"/rest/{version}")

    @r.get(
        f"{base}/resources/{{name}}/openapi",
        auth=MANAGE,
        tags=["resources"],
        summary="The resource's compiled routes",
    )
    async def compiled_routes(ctx: HttpContext, name: str):
        version = ctx.query_params.get("version", "v1")
        state = await platform.state_for_version(version)
        document = environment_document(await state.compiled(), state, f"/rest/{version}")
        prefix = f"/rest/{version}/{name}"
        return {
            "paths": {
                path: spec
                for path, spec in document.get("paths", {}).items()
                if path == prefix or path.startswith(prefix + "/")
            }
        }

    # ── database console ─────────────────────────────────────────────────

    @r.get(f"{base}/database", auth=MANAGE, tags=["database"], summary="Database overview")
    async def database_overview(ctx: HttpContext):
        state = await platform.state()
        source = await state.source()
        found = await state.catalog()
        managed = {spec.table: name for name, spec in state.specs.items()}
        own = found["schema"]
        return {
            "dialect": source.dialect,
            "schema": own,
            "schemas": found["schemas"],
            "tables": [
                {
                    **table,
                    "resource": managed.get(table["name"]) if table["schema"] == own else None,
                }
                for table in found["tables"]
            ],
        }

    @r.get(
        f"{base}/database/tables/{{table}}",
        auth=MANAGE,
        tags=["database"],
        summary="Describe a table",
    )
    async def describe(ctx: HttpContext, table: str):
        state = await platform.state()
        source = await state.source()
        schema, view = await _opened_schema(state, source, _requested_schema(ctx))
        if table not in await db_inspect.list_tables(view, schema):
            raise HTTPException(status_code=404, detail=f"no table {table!r}")
        description = await db_inspect.describe_table(view, table, schema)
        rows = await view.fetch(
            f"SELECT COUNT(*) AS total FROM {qualified(source.dialect, table, schema)}"
        )
        description["rows"] = int(rows[0]["total"]) if rows else 0
        description["locked"] = db_inspect.schema_is_locked(schema, source) if schema else False
        return description

    @r.get(
        f"{base}/database/tables/{{table}}/rows",
        auth=MANAGE,
        tags=["database"],
        summary="Browse a table",
    )
    async def table_rows(ctx: HttpContext, table: str):
        state = await platform.state()
        source = await state.source()
        schema, view = await _opened_schema(state, source, _requested_schema(ctx))
        if table not in await db_inspect.list_tables(view, schema):
            raise HTTPException(status_code=404, detail=f"no table {table!r}")
        q = ctx.query_params
        limit = max(1, min(int(q.get("limit", 50)), 500))
        offset = max(0, int(q.get("offset", 0)))
        dialect = source.dialect
        # Sorting and filtering name columns, which cannot be bound as parameters, so only the table's real
        # columns are accepted; values are always bound.
        columns = {c["name"] for c in (await db_inspect.describe_table(view, table, schema))["columns"]}
        relation = qualified(dialect, table, schema)

        def param(n: int) -> str:
            return f"${n}"

        where, args = "", []
        column, value = q.get("filter_column", ""), q.get("filter_value", "")
        if column:
            if column not in columns:
                raise HTTPException(status_code=400, detail=f"no column {column!r}")
            op = q.get("filter_op", "contains")
            target = quote(dialect, column)
            if op == "eq":
                where, args = (
                    f" WHERE CAST({target} AS TEXT) = {param(1)}",
                    [value],
                )
            elif op == "contains":
                where, args = (
                    f" WHERE LOWER(CAST({target} AS TEXT)) LIKE LOWER({param(1)})",
                    [f"%{value}%"],
                )
            elif op == "null":
                where = f" WHERE {target} IS NULL"
            elif op == "not_null":
                where = f" WHERE {target} IS NOT NULL"
            else:
                raise HTTPException(
                    status_code=400, detail="filter_op must be eq, contains, null or not_null"
                )
        order = ""
        order_args: list[Any] = []
        if sort := q.get("sort", ""):
            if sort not in columns:
                raise HTTPException(status_code=400, detail=f"no column {sort!r}")
            direction = "DESC" if q.get("order", "asc").lower() == "desc" else "ASC"
            order = f" ORDER BY {quote(dialect, sort)} {direction}"
        if query := q.get("q", "").strip():
            resource = next(
                (model for model in state.resources.values() if model.table == table), None
            )
            search = (
                ((resource.operations or {}).get("list") or {}).get("search") if resource else None
            )
            fields = (search or {}).get("fields") or []
            if not fields:
                raise HTTPException(
                    status_code=400,
                    detail=f"{table} does not support search; set operations.list.search.fields",
                )
            try:
                condition, condition_args, relevance, order_args = raw_search(
                    dialect,
                    [quote(dialect, name) for name in fields],
                    query,
                    param,
                    start=len(args) + 1,
                )
            except SqlError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            if condition:
                where = f"{where} AND ({condition})" if where else f" WHERE ({condition})"
                args += condition_args
                if not order:
                    order = relevance
                else:
                    order_args = []
        n = len(args) + len(order_args)
        rows = await view.fetch(
            f"SELECT * FROM {relation}{where}{order} LIMIT {param(n + 1)} OFFSET {param(n + 2)}",
            [*args, *order_args, limit, offset],
        )
        total = None
        if where:
            counted = await view.fetch(
                f"SELECT COUNT(*) AS total FROM {relation}{where}", args
            )
            total = int(counted[0]["total"]) if counted else 0
        # Browsing the platform's own tables: what holds a secret (hashes, tokens, keys) is shown as dots, never sent.
        locked = bool(schema) and db_inspect.schema_is_locked(schema, source)
        return {
            "data": [{k: decode_value(None, v) for k, v in (db_inspect.mask_secrets(row) if locked else row).items()} for row in rows],
            "limit": limit,
            "offset": offset,
            # Set when a filter applies: how many rows match it.
            "total": total,
        }

    @r.delete(
        f"{base}/database/tables/{{table}}",
        auth=MANAGE,
        tags=["database"],
        summary="Drop a table",
    )
    async def drop_table(ctx: HttpContext, table: str):
        state = await platform.state()
        source = await state.source()
        opened, view = await _opened_schema(state, source, _requested_schema(ctx))
        if opened and db_inspect.schema_is_locked(opened, source):
            raise HTTPException(
                status_code=403,
                detail=f"schema {opened!r} is read-only; only public can be changed",
            )
        if table.startswith(schema.INTERNAL_TABLE_PREFIXES):
            # A parked rollback table is still protected while its resource
            # exists, but once that definition is gone it is an orphan and can
            # be removed from the table editor like any other leftover table.
            parked = PARKED.match(table)
            managed_tables = {spec.table for spec in state.specs.values()}
            if not (parked and parked.group(3) not in managed_tables):
                raise HTTPException(
                    status_code=403, detail=f"table {table!r} is managed by Pawabase"
                )
        if table not in await db_inspect.list_tables(view, opened):
            raise HTTPException(status_code=404, detail=f"no table {table!r}")
        managed = {spec.table: name for name, spec in state.specs.items()} if not opened or opened == (source.schema or "public") else {}
        if (resource := managed.get(table)) is not None:
            raise HTTPException(
                status_code=409,
                detail=f"table {table!r} backs resource {resource!r}; delete that definition first",
            )
        confined = await developer_source(platform, state)
        statement = (
            drop_table_sql(source.dialect, table)
            if not opened
            else f"DROP TABLE IF EXISTS {qualified(source.dialect, table, opened)}"
        )
        await confined.execute(statement)
        await audit(ctx, "database.table_dropped", target=table)
        await platform.cache_invalidate(state, [f"resource:{name}" for name in state.specs])
        return no_content()

    @r.post(
        f"{base}/database/query",
        auth=MANAGE,
        tags=["database"],
        request_model=QueryBody,
        summary="Run SQL",
    )
    async def run_query(ctx: HttpContext, payload: QueryBody):
        state = await platform.state()
        source = await state.source()
        validate_statement(payload.sql, source.dialect)
        read_only = is_read_only(payload.sql, source.dialect)
        confined = await developer_source(platform, state, read_only=read_only)
        if not read_only and not payload.allow_write:
            raise HTTPException(
                status_code=400, detail="this statement writes; set allow_write to run it"
            )
        if not read_only and not removes_data(payload.sql, source.dialect):
            # Over the plan's database size, the console can still delete and drop to get back under it.
            await quotas.check_database(state)
        try:
            if read_only:
                rows = await run_within(
                    confined, fetch_read_only(confined, payload.sql, payload.params), platform.settings.query_timeout
                )
                result = {
                    "rows": [
                        {k: decode_value(None, v) for k, v in row.items()} for row in rows[:5000]
                    ],
                    "truncated": len(rows) > 5000,
                }
            else:
                affected = await run_within(
                    confined, confined.execute(payload.sql, payload.params), platform.settings.query_timeout
                )
                result = {"rows": [], "affected": affected}
        except TimeoutError as exc:
            raise HTTPException(status_code=504, detail="the query timed out") from exc
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}") from exc
        if not read_only:
            await audit(ctx, "database.write", details={"sql": payload.sql[:2000]})
            await platform.cache_invalidate(state, [f"resource:{name}" for name in state.specs])
            warnings = await ddl.advise(source, state.specs, payload.sql)
            if warnings:
                # The shape of a table changed: a capture trigger that lists its columns must be laid down again.
                await cdc.apply(platform)
                result["warnings"] = warnings
                await audit(
                    ctx,
                    "database.structure_changed",
                            details={"sql": payload.sql[:500], "warnings": [w["title"] for w in warnings]},
                )
        return result

    # ── saved queries ────────────────────────────────────────────────────

    @r.get(
        f"{base}/database/queries",
        auth=MANAGE,
        tags=["database"],
        summary="Queries saved in the SQL editor",
    )
    async def saved_queries(ctx: HttpContext):
        rows = await SavedQuery.all().order_by("name")
        return {"data": [dump(row) for row in rows]}

    @r.post(
        f"{base}/database/queries",
        auth=MANAGE,
        tags=["database"],
        request_model=SavedQueryBody,
        summary="Save a query in the SQL editor",
    )
    async def save_query(ctx: HttpContext, payload: SavedQueryBody):
        if await SavedQuery.filter(name=payload.name).exists():
            raise HTTPException(
                status_code=409, detail=f"a saved query is already named {payload.name!r}"
            )
        row = await SavedQuery.create(updated_by=actor(ctx), **payload.model_dump())
        await audit(ctx, "database.query_saved", target=payload.name)
        return created(dump(row))

    @r.put(
        f"{base}/database/queries/{{query_id}}",
        auth=MANAGE,
        tags=["database"],
        request_model=SavedQueryBody,
        summary="Change a saved query",
    )
    async def update_query(ctx: HttpContext, query_id: str, payload: SavedQueryBody):
        row = await SavedQuery.get_or_none(id=query_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such saved query")
        if await SavedQuery.filter(name=payload.name).exclude(id=query_id).exists():
            raise HTTPException(
                status_code=409, detail=f"a saved query is already named {payload.name!r}"
            )
        row.name, row.description, row.sql, row.updated_by = (
            payload.name,
            payload.description,
            payload.sql,
            actor(ctx),
        )
        await row.save()
        return dump(row)

    @r.delete(
        f"{base}/database/queries/{{query_id}}",
        auth=MANAGE,
        tags=["database"],
        summary="Delete a saved query",
    )
    async def delete_query(ctx: HttpContext, query_id: str):
        row = await SavedQuery.get_or_none(id=query_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such saved query")
        await row.delete()
        await audit(ctx, "database.query_deleted", target=row.name)
        return no_content()


def _requested_schema(ctx: HttpContext) -> str | None:
    """The schema named on the request, or none when Studio is on the connection's own schema."""
    raw = (ctx.query_params.get("schema") or "").strip()
    if not raw:
        return None
    try:
        check_identifier(raw)
    except SqlError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return raw


async def _opened_schema(state: Any, source: Any, schema: str | None) -> tuple[str | None, Any]:
    """Confirm *schema* exists, and answer it with the connection to read it with. A schema other than the one tablo works in (auth, storage, flows...)
    is read through the read-only login that can enter it, when the instance has one. ``None`` keeps the old search-path behaviour."""
    if not schema:
        return None, source
    if source.dialect == "sqlite":
        if schema == source.schema:
            return schema, source
        if schema not in await db_inspect.list_schema_names(source):
            raise HTTPException(status_code=404, detail=f"no schema {schema!r}")
        return schema, await state.schema_source(schema)
    reader = await state.reader()
    view = reader if reader is not None and db_inspect.schema_is_locked(schema, source) else source
    if schema not in await db_inspect.list_schema_names(reader or source):
        raise HTTPException(status_code=404, detail=f"no schema {schema!r}")
    return schema, view
