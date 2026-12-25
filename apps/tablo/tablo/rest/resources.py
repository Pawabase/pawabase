"""Resource operations compiled into Sillo routes.

For a Resource ``posts`` with operations enabled, this registers::

    GET    /posts           list    (filter, sort, paginate, expand, select, search)
    GET    /posts/{id}      get
    POST   /posts           create  (request_model from the fields)
    PATCH  /posts/{id}      update  (partial request_model)
    DELETE /posts/{id}      delete

Each is an ordinary Sillo route: a Pydantic ``request_model`` compiled from
the field definitions, a policy gate (a ``useAuth`` subclass) on ``auth=``, an
optional rate limit, and OpenAPI metadata. Sillo does the validation, the gating
and the documentation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from gatekit import credential_context, note, policy_context, principal_of
from pydantic import BaseModel, Field, create_model, model_validator
from sillo import HttpContext, Query, no_content
from sillo import json as json_response
from sillo.exceptions import HTTPException
from sillo.helpers.strings import pascal_case
from gatekit.policy.engine import record_columns

from tablo.definitions.fields import compile_model
from tablo.engine import embedding
from tablo.engine.embedding import vector_fields
from tablo.engine.sql import SqlError
from tablo.engine.store import (
    MAX_PAGE_SIZE,
    MAX_UNPAGINATED,
    Filter,
    ResourceSpec,
    parse_filters,
    parse_sort,
)
from tablo.engine.vectors import MAX_RESULTS
from tablo.engine.vectors import check_field as check_vector_field
from tablo.platform import quotas
from tablo.platform.ids import is_ulid
from tablo.platform.ratelimit import rate_limit_middleware
from tablo.rest.changes import after_write, resource_tag
from tablo.rest.common import PLAN_SCOPE_KEY, PlanGate, cache_key
from tablo.rest.errors import (
    FORBIDDEN,
    NOT_FOUND,
    UNAUTHENTICATED,
    UNPROCESSABLE,
    responses,
)
from tablo.rest.presentation import present_record

if TYPE_CHECKING:
    from sillo import SilloApp

    from tablo.definitions.state import DataState

OPERATIONS = ("list", "get", "create", "update", "delete")
DEFAULT_POLICY = "authenticated"


class SimilarBody(BaseModel):
    """What a similarity search is asked: a ``vector``, or ``text`` for the field's own embedding model to turn into one."""

    text: str | None = Field(
        default=None, max_length=8000, description="Text to embed and search with"
    )
    vector: list[float] | None = Field(default=None, max_length=16000, description="A query vector")
    field: str | None = Field(
        default=None, description="The vector field; optional when there is one"
    )
    metric: Literal["cosine", "l2", "ip"] = "cosine"
    limit: int = Field(default=10, ge=1, le=MAX_RESULTS)
    max_distance: float | None = Field(
        default=None, description="Leave out records further away than this"
    )

    @model_validator(mode="after")
    def _one_query(self) -> SimilarBody:
        if (self.text is None) == (self.vector is None):
            raise ValueError("send either text or vector")
        return self


def operation_settings(resource: Any, operation: str) -> dict[str, Any] | None:
    settings = (resource.operations or {}).get(operation)
    if not settings or not settings.get("enabled"):
        return None
    return settings


def _coerce_id(spec: ResourceSpec, raw: str) -> Any:
    if spec.id_type == "integer":
        if not raw.isdigit():
            raise HTTPException(status_code=404, detail="Not found")
        return int(raw)
    if spec.id_type == "ulid":
        if not is_ulid(raw):
            raise HTTPException(status_code=404, detail="Not found")
        return raw.upper()
    return raw


def _auth_actor(ctx: HttpContext) -> str | None:
    user = principal_of(ctx)
    return user.identity if user is not None and user.is_authenticated else None


def _is_service(ctx: HttpContext) -> bool:
    return bool(credential_context(ctx).get("is_service"))


def _refuse_hidden_columns(ctx: HttpContext, spec: Any, filters: list, sort: str | None) -> None:
    """Write-only columns are never returned, so they must not be probed by filtering or sorting."""
    if _is_service(ctx):
        return
    hidden = {name for name, field in spec.field_map.items() if field.get("write_only")}
    used = {f.column for f in filters}
    for part in (sort or "").split(","):
        used.add(part.strip().lstrip("-+"))
    bad = sorted(used & hidden)
    if bad:
        raise HTTPException(
            status_code=400, detail=f"cannot filter or sort on write-only field {bad[0]!r}"
        )


async def _present(state: DataState, resource: Any, ctx: HttpContext, data: Any) -> Any:
    return await present_record(state, resource, data, policy_context(ctx))


async def _readable(
    state: DataState, ctx: HttpContext, resource_name: str, items: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The related rows the caller could read directly, shaped as a direct read would be.

    An expansion is a read of another resource, so it answers to that
    resource's own read policy (``get``, else ``list``). Without this, a relation
    was a side door: ``invoices?expand=payments`` returned the payments
    ledger to callers the ``payments`` policy refuses.
    """
    target = state.resources.get(resource_name)
    settings = None
    if target is not None:
        settings = operation_settings(target, "get") or operation_settings(target, "list")
    if settings is None:
        # No public read of the target at all: only service credentials see it.
        return await _present(state, target, ctx, items) if target and _is_service(ctx) else []
    policy = settings.get("policy") or DEFAULT_POLICY
    kept = [
        item
        for item in items
        if await state.engine.check(policy, policy_context(ctx, record=item))
    ]
    if kept:
        kept = await _present(state, target, ctx, kept)
    return kept


async def _expand(
    state: DataState,
    ctx: HttpContext,
    spec: ResourceSpec,
    rows: list[dict[str, Any]],
    names: list[str],
) -> None:
    """Attach ``belongs_to`` and ``has_many`` relations requested with ``?expand=``.

    Related rows are filtered by the related resource's read policy
    (see :func:`_readable`).
    """
    relations = {relation["name"]: relation for relation in spec.relations}
    for name in names:
        relation = relations.get(name)
        if relation is None:
            raise HTTPException(status_code=400, detail=f"{spec.name} has no relation {name!r}")
        target = await state.store(relation["resource"])
        if relation.get("type", "belongs_to") == "belongs_to":
            ids = sorted(
                {
                    row.get(relation["field"])
                    for row in rows
                    if row.get(relation["field"]) is not None
                },
                key=str,
            )
            fetched = await target.get_many(target.spec.primary_key, ids)
            related = {
                str(item[target.spec.primary_key]): item
                for item in await _readable(state, ctx, relation["resource"], fetched)
            }
            for row in rows:
                row[name] = related.get(str(row.get(relation["field"])))
        else:  # has_many: relation["field"] is the foreign key on the target
            ids = [row[spec.primary_key] for row in rows]
            children = await _readable(
                state, ctx, relation["resource"], await target.get_many(relation["field"], ids)
            )
            for row in rows:
                row[name] = [
                    child
                    for child in children
                    if str(child.get(relation["field"])) == str(row[spec.primary_key])
                ]


def register_resource(app: SilloApp, state: DataState, resource: Any) -> list[str]:
    """Add the enabled operations of *resource* to *app*. Returns route summaries."""
    spec = state.specs[resource.name]
    platform = state.platform
    title = pascal_case(resource.name)
    tags = [resource.name, *(resource.tags or [])]
    registered: list[str] = []
    registry = state.compiled_schemas
    read_model = compile_model(
        f"{title}",
        # Vector fields stay out of the read shape: they are left out of responses unless asked for, and a null would read as "no vector".
        [f for f in spec.fields if f.get("type") != "vector"]
        + [
            {
                "name": spec.primary_key,
                "type": spec.id_type if spec.id_type in ("uuid", "ulid") else "integer",
                "read_only": True,
            }
        ],
        mode="read",
        registry=registry,
    )
    namespace = f"rl:{resource.name}"
    limits = rate_limit_middleware(resource.rate_limit, namespace, platform.redis)
    base = f"/{resource.name}"
    item = f"/{resource.name}/{{id}}"

    def gate(operation: str, settings: dict[str, Any]) -> PlanGate:
        scope = "resource:read" if operation in ("list", "get") else "resource:write"
        return PlanGate(settings.get("policy") or DEFAULT_POLICY, state=state, scope=scope)

    # ── list ─────────────────────────────────────────────────────────────
    settings = operation_settings(resource, "list")
    if settings:
        # Captured now: ``settings`` is reassigned for the operations below.
        search_fields = (settings.get("search") or {}).get("fields") or ()
        page_model = create_model(
            f"{title}Page",
            __base__=BaseModel,
            data=(list[read_model], ...),
            page=(int | None, None),
            per_page=(int | None, None),
            total=(int | None, None),
        )

        async def list_records(
            ctx: HttpContext,
            page=Query(1, type=int, ge=1, description="Page number, from 1"),
            per_page=Query(20, type=int, ge=1, le=MAX_PAGE_SIZE, description="Records per page"),
            paginate=Query(
                True,
                type=bool,
                description=f"Set false to get every match in one response (up to {MAX_UNPAGINATED})",
            ),
            sort=Query(
                None, type=str, description="Comma-separated fields; prefix with - for descending"
            ),
            select=Query(None, type=str, description="Comma-separated fields to return"),
            expand=Query(None, type=str, description="Comma-separated relations to include"),
            q=Query(
                None,
                type=str,
                description="Full-text search over the resource's configured search fields",
            ),
            count=Query(
                False,
                type=bool,
                description="Set true to get `total`, the number of matches, on every page. It takes a second query; without it `total` is null until the last page",
            ),
        ):
            plan = ctx.scope[PLAN_SCOPE_KEY]
            store = await state.store(resource.name)
            filters = parse_filters(ctx.query_params, spec)
            _refuse_hidden_columns(ctx, spec, filters, sort)
            filters += [Filter(column, "eq", value) for column, value in plan.filters.items()]
            if q and q.strip() and not search_fields:
                raise HTTPException(
                    status_code=400,
                    detail=f"{resource.name} does not support search; set operations.list.search.fields",
                )
            columns = [c.strip() for c in select.split(",") if c.strip()] if select else None
            if columns and spec.primary_key not in columns:
                columns.append(spec.primary_key)
            key = None
            if resource.cache_ttl:
                key = f"res:{resource.name}:list:{cache_key(ctx, sorted(ctx.query_params.items()))}"
                cached = await platform.cache_get(state, key)
                if cached is not None:
                    return cached
            if not paginate:
                page = per_page = None
            rows, total = await store.list(
                filters=filters,
                sort=parse_sort(sort, spec),
                # One more than allowed, to tell "exactly the cap" from "more than the cap".
                limit=per_page or MAX_UNPAGINATED + 1,
                offset=(page - 1) * per_page if page else 0,
                cap=MAX_PAGE_SIZE if page else MAX_UNPAGINATED + 1,
                # Policies and expansions may need columns omitted by select.
                select=None,
                search=q,
                search_fields=search_fields,
                count=count and plan.residual is None,
            )
            if page is None and len(rows) > MAX_UNPAGINATED:
                raise HTTPException(
                    status_code=400,
                    detail=f"more than {MAX_UNPAGINATED} records match; narrow with filters or use pagination",
                )
            if plan.residual is not None:
                context = policy_context(ctx)
                rows = [
                    row
                    for row in rows
                    if await state.engine.row_allowed(plan, {**context, "record": row})
                ]
                total = None  # a per-row policy makes the database total unreliable
            if expand:
                await _expand(
                    state,
                    ctx,
                    spec,
                    rows,
                    [name.strip() for name in expand.split(",") if name.strip()],
                )
            if not columns:
                embedding.strip(rows, spec)
            if columns:
                # Validate projection even for an empty result set.
                for column in columns:
                    store._column(column)
                expanded = {name.strip() for name in (expand or "").split(",")}
                rows = [
                    {k: v for k, v in row.items() if k in columns or k in expanded} for row in rows
                ]
            body = {
                "data": await _present(state, resource, ctx, rows),
                "page": page,
                "per_page": per_page,
                "total": total,
            }
            if key:
                await platform.cache_set(
                    state, key, body, ttl=resource.cache_ttl, tags=[resource_tag(resource.name)]
                )
            return body

        app.get(
            base,
            handler=list_records,
            name=f"{resource.name}.list",
            summary=f"List {resource.name}",
            description=resource.description or None,
            tags=tags,
            auth=gate("list", settings),
            response_model=page_model,
            responses=responses(UNAUTHENTICATED, FORBIDDEN),
            middleware=limits,
        )
        registered.append(f"GET {base}")

    # ── similar ──────────────────────────────────────────────────────────
    # Search by meaning: part of reading, so it takes the list operation's policy and the same pushdown.
    settings = operation_settings(resource, "list")
    if settings and vector_fields(spec):

        async def similar_records(ctx: HttpContext, payload):
            plan = ctx.scope[PLAN_SCOPE_KEY]
            store = await state.store(resource.name)
            try:
                column = check_vector_field(spec, payload.field)
                query = payload.vector
                if query is None:
                    config = column.get("embed")
                    if not config:
                        raise HTTPException(
                            status_code=422,
                            detail=f"{column['name']} has no embed model to turn text into a vector; send a vector",
                        )
                    (query,) = await embedding.embed_texts(
                        platform, config["model"], [payload.text], source="query"
                    )
                    embedding.check_width(column, query)
                filters = parse_filters(ctx.query_params, spec)
                _refuse_hidden_columns(ctx, spec, filters, None)
                filters += [Filter(c, "eq", v) for c, v in plan.filters.items()]
                rows, _ = await store.list(
                    filters=filters,
                    limit=payload.limit,
                    count=False,
                    near={
                        "field": column["name"],
                        "vector": query,
                        "metric": payload.metric,
                        "max_distance": payload.max_distance,
                    },
                )
            except SqlError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            if plan.residual is not None:
                context = policy_context(ctx)
                rows = [
                    row
                    for row in rows
                    if await state.engine.row_allowed(plan, {**context, "record": row})
                ]
            distances = [row.get("distance") for row in rows]
            embedding.strip(rows, spec)
            presented = await _present(state, resource, ctx, rows)
            if isinstance(presented, list) and len(presented) == len(distances):
                for item, distance in zip(presented, distances, strict=True):
                    if isinstance(item, dict):
                        item["distance"] = distance
            return {"data": presented, "metric": payload.metric or "cosine", "count": len(rows)}

        app.post(
            f"{base}/similar",
            handler=similar_records,
            name=f"{resource.name}.similar",
            summary=f"Find {resource.name} records closest in meaning",
            description=(
                "Send `text` (embedded with the field's model) or a `vector`. Records come back closest first, "
                "each with a `distance` (smaller is closer)."
            ),
            tags=tags,
            request_model=SimilarBody,
            auth=gate("list", settings),
            responses=responses(UNAUTHENTICATED, FORBIDDEN, UNPROCESSABLE),
            middleware=limits,
        )
        registered.append(f"POST {base}/similar")

    # ── get ──────────────────────────────────────────────────────────────
    settings = operation_settings(resource, "get")
    if settings:

        async def get_record(
            ctx: HttpContext,
            id: str,
            expand=Query(None, type=str, description="Comma-separated relations to include"),
            vectors=Query(
                None, type=str, description="true to include vector fields, left out by default"
            ),
        ):
            plan = ctx.scope[PLAN_SCOPE_KEY]
            record_id = _coerce_id(spec, id)
            key = None
            if resource.cache_ttl:
                key = f"res:{resource.name}:get:{cache_key(ctx, id, expand)}"
                cached = await platform.cache_get(state, key)
                if cached is not None:
                    return cached
            store = await state.store(resource.name)
            record = await store.get(record_id)
            if record is None or any(str(record.get(k)) != str(v) for k, v in plan.filters.items()):
                raise HTTPException(status_code=404, detail="Not found")
            if plan.residual is not None and not await state.engine.row_allowed(
                plan, {**policy_context(ctx), "record": record}
            ):
                raise HTTPException(status_code=404, detail="Not found")
            if expand:
                await _expand(
                    state,
                    ctx,
                    spec,
                    [record],
                    [name.strip() for name in expand.split(",") if name.strip()],
                )
            if (vectors or "").lower() != "true":
                embedding.strip([record], spec)
            body = await _present(state, resource, ctx, record)
            if key:
                await platform.cache_set(
                    state, key, body, ttl=resource.cache_ttl, tags=[resource_tag(resource.name)]
                )
            return body

        app.get(
            item,
            handler=get_record,
            name=f"{resource.name}.get",
            summary=f"Get one {resource.name} record",
            tags=tags,
            auth=gate("get", settings),
            response_model=read_model,
            responses=responses(UNAUTHENTICATED, FORBIDDEN, NOT_FOUND),
            middleware=limits,
        )
        registered.append(f"GET {item}")

    # ── create ───────────────────────────────────────────────────────────
    settings = operation_settings(resource, "create")
    if settings:
        create_model_ = compile_model(
            f"{title}Create", spec.fields, mode="create", registry=registry
        )
        create_policy = settings.get("policy") or DEFAULT_POLICY

        async def create_record(ctx: HttpContext, payload):
            # Defaults count as values; unset optional fields are simply absent.
            full = payload.model_dump(mode="json")
            data = {k: v for k, v in full.items() if k in payload.model_fields_set or v is not None}
            if resource.owner_field:
                actor = _auth_actor(ctx)
                if actor is not None:
                    data[resource.owner_field] = actor
                elif not _is_service(ctx):
                    raise HTTPException(status_code=401, detail="Authentication required")
            decision = await state.engine.check(
                create_policy, policy_context(ctx, record=data, input=data)
            )
            if not decision:
                raise HTTPException(status_code=403, detail=decision.reason)
            await quotas.check_database(state)
            await embedding.fill(platform, spec, data)
            store = await state.store(resource.name)
            record = await store.create(data)
            embedding.strip([record], spec)
            await after_write(
                platform,
                state,
                resource.name,
                "created",
                record,
                actor=_auth_actor(ctx),
            )
            note("resource", f"{resource.name}.created")
            return json_response(await _present(state, resource, ctx, record), status_code=201)

        app.post(
            base,
            handler=create_record,
            name=f"{resource.name}.create",
            summary=f"Create a {resource.name} record",
            tags=tags,
            request_model=create_model_,
            auth=gate("create", settings),
            # 201, not 200 — so this goes through `responses=` rather than
            # `response_model=`, which always documents its schema under 200.
            responses=responses(
                {201: read_model},
                UNAUTHENTICATED,
                FORBIDDEN,
                UNPROCESSABLE,
            ),
            middleware=limits,
        )
        registered.append(f"POST {base}")

    # ── update ───────────────────────────────────────────────────────────
    settings = operation_settings(resource, "update")
    if settings:
        update_model = compile_model(
            f"{title}Update", spec.fields, mode="update", registry=registry
        )
        update_policy = settings.get("policy") or DEFAULT_POLICY

        async def update_record(ctx: HttpContext, id: str, payload):
            data = payload.model_dump(exclude_unset=True, mode="json")
            if resource.owner_field:
                data.pop(resource.owner_field, None)
            record_id = _coerce_id(spec, id)
            store = await state.store(resource.name)
            existing = await store.get(record_id)
            if existing is None:
                raise HTTPException(status_code=404, detail="Not found")
            decision = await state.engine.check(
                update_policy, policy_context(ctx, record=existing, input=data)
            )
            if not decision:
                raise HTTPException(
                    status_code=404 if not _auth_actor(ctx) else 403, detail=decision.reason
                )
            if not _is_service(ctx):
                policy = state.engine.resolve_ref(update_policy)
                moved = record_columns(policy.condition) & {
                    k for k, v in data.items() if existing.get(k) != v
                }
                if moved:
                    raise HTTPException(
                        status_code=403,
                        detail=f"{', '.join(sorted(moved))} decides who may change this record and cannot be changed",
                    )
            await embedding.fill(platform, spec, data, existing=existing)
            record = await store.update(record_id, data)
            embedding.strip([record], spec)
            await after_write(
                platform,
                state,
                resource.name,
                "updated",
                record,
                actor=_auth_actor(ctx),
            )
            return await _present(state, resource, ctx, record)

        for method in ("patch", "put"):
            getattr(app, method)(
                item,
                handler=update_record,
                name=f"{resource.name}.update.{method}",
                summary=f"Update a {resource.name} record",
                tags=tags,
                request_model=update_model,
                auth=gate("update", settings),
                response_model=read_model,
                responses=responses(UNAUTHENTICATED, FORBIDDEN, NOT_FOUND, UNPROCESSABLE),
                middleware=limits,
                exclude_from_schema=method == "put",
            )
        registered.append(f"PATCH {item}")

    # ── delete ───────────────────────────────────────────────────────────
    settings = operation_settings(resource, "delete")
    if settings:
        delete_policy = settings.get("policy") or DEFAULT_POLICY

        async def delete_record(ctx: HttpContext, id: str):
            record_id = _coerce_id(spec, id)
            store = await state.store(resource.name)
            existing = await store.get(record_id)
            if existing is None:
                raise HTTPException(status_code=404, detail="Not found")
            decision = await state.engine.check(
                delete_policy, policy_context(ctx, record=existing)
            )
            if not decision:
                raise HTTPException(
                    status_code=404 if not _auth_actor(ctx) else 403, detail=decision.reason
                )
            await store.delete(record_id)
            await after_write(
                platform,
                state,
                resource.name,
                "deleted",
                existing,
                actor=_auth_actor(ctx),
            )
            return no_content()

        app.delete(
            item,
            handler=delete_record,
            name=f"{resource.name}.delete",
            summary=f"Delete a {resource.name} record",
            tags=tags,
            auth=gate("delete", settings),
            responses=responses(
                {204: {"description": "Deleted. No response body."}},
                UNAUTHENTICATED,
                FORBIDDEN,
                NOT_FOUND,
            ),
            middleware=limits,
        )
        registered.append(f"DELETE {item}")

    return registered
