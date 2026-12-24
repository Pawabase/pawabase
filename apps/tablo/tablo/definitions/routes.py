"""CRUD for tablo's definitions (schemas, transformers, resources), validated before they are stored.

Each kind gets the same five routes under ``/rest/v1/manage/<kind>``: list, create, get, replace, delete. A definition that
cannot work is refused with a 422 that says why, rather than being stored and failing later.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from gatekit.policy.engine import PolicyEngine, PolicyError

from tablo.capture import cdc
from tablo.container import Tablo
from tablo.database.engine import refuse_vectors
from tablo.definitions.bodies import ResourceBody, SchemaBody, TransformerBody
from tablo.definitions.fields import SchemaError, validate_fields
from tablo.definitions.models import Resource, SchemaDef, TransformerDef
from tablo.definitions.transformers import TransformerError, validate_transformer
from tablo.engine import indexes as declared_indexes
from tablo.engine import search as resource_search
from tablo.engine.sql import SqlError
from tablo.engine.store import ResourceSpec
from tablo.platform.http import MANAGE, actor, changed, dump, restoring
from tablo.structure import schema as table_schema

RESERVED_RESOURCE_NAMES = {"docs", "openapi.json", "x", "rpc", "health", "internal", "platform", "manage"}
#: The tag of the tables ai keeps behind knowledge bases.
KNOWLEDGE_TAG = "knowledge"


def _invalid(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


# ── validation ───────────────────────────────────────────────────────────────


def _check_policy_ref(engine: PolicyEngine, ref: Any, where: str) -> None:
    if ref is None:
        return
    try:
        engine.resolve_ref(ref)
    except PolicyError as exc:
        raise _invalid(f"{where}: {exc}") from exc


async def validate_schema(platform, body: SchemaBody) -> dict[str, Any]:
    try:
        validate_fields(body.fields)
    except SchemaError as exc:
        raise _invalid(str(exc)) from exc
    return {"name": body.name, "description": body.description, "fields_": body.fields}


async def validate_transformer_body(platform, body: TransformerBody) -> dict[str, Any]:
    try:
        validate_transformer(body.definition)
    except TransformerError as exc:
        raise _invalid(str(exc)) from exc
    return body.model_dump()


async def validate_resource(platform, body: ResourceBody) -> dict[str, Any]:
    if body.name in RESERVED_RESOURCE_NAMES:
        raise _invalid(f"{body.name!r} is reserved")
    try:
        validate_fields(body.fields)
    except SchemaError as exc:
        raise _invalid(str(exc)) from exc
    engine = (await platform.state()).engine
    for operation, settings in body.operations.items():
        _check_policy_ref(engine, settings.policy, f"operations.{operation}.policy")
    for index, relation in enumerate(body.relations):
        if not {"name", "resource", "field"} <= set(relation):
            raise _invalid(f"relations[{index}] needs name, resource and field")
        if relation.get("type", "belongs_to") not in ("belongs_to", "has_many"):
            raise _invalid(f"relations[{index}].type is belongs_to or has_many")
    if body.rate_limit and not body.rate_limit.get("limit"):
        raise _invalid("rate_limit needs a limit")
    names = {f["name"] for f in body.fields if isinstance(f, dict) and "name" in f} | {
        body.primary_key
    }
    if body.timestamps:
        names |= {"created_at", "updated_at"}
    if body.owner_field:
        names.add(body.owner_field)
    for operation, settings in body.operations.items():
        if settings.search is None:
            continue
        if operation != "list":
            raise _invalid(f"operations.{operation}.search: search is a list-operation setting")
        spec = ResourceSpec(
            name=body.name,
            table=body.table or body.name,
            primary_key=body.primary_key,
            id_type=body.id_type,
            fields=body.fields,
            timestamps=body.timestamps,
            owner_field=body.owner_field,
        )
        try:
            resource_search.check_fields(spec, settings.search.fields)
        except SqlError as exc:
            raise _invalid(f"operations.list.search: {exc}") from exc
    try:
        dialect = (await (await platform.state()).source()).dialect
    except Exception:  # a database that cannot be reached still accepts a definition
        dialect = None
    refuse_vectors(dialect, body.fields)
    if body.capture and dialect is not None and not cdc.supported(dialect):
        raise _invalid(
            f"capture: changes cannot be captured on {dialect} (PostgreSQL only)"
        )
    try:
        declared = declared_indexes.clean(body.indexes or [], names, dialect=dialect)
    except SqlError as exc:
        raise _invalid(f"indexes: {exc}") from exc
    data = body.model_dump(exclude={"provision_table", "apply_schema", "confirm"})
    data["indexes"] = [index.view() for index in declared]
    data["fields_"] = data.pop("fields")
    data["table"] = body.table or body.name
    data["operations"] = {op: settings.model_dump() for op, settings in body.operations.items()}
    return data


def refuse_integer_keys(data: dict[str, Any]) -> None:
    """New resources are keyed by ULID or UUID, never an auto-increment integer.

    Existing integer-keyed resources keep working and can be re-saved; only
    creating one is refused.
    """
    if data.get("id_type") == "integer":
        raise _invalid(
            "id_type 'integer' is not available for new resources: use 'ulid' (the default) or 'uuid'"
        )


def keep_key_type(existing_id_type: str | None, data: dict[str, Any], body: Any) -> None:
    """A replacement that does not name ``id_type`` keeps the resource's; naming a different one is refused.

    Records already carry keys of the old type, and migrate never retypes a column.
    """
    if existing_id_type is None:
        return
    if "id_type" not in getattr(body, "model_fields_set", ()):
        data["id_type"] = existing_id_type
    elif data.get("id_type") != existing_id_type:
        raise HTTPException(
            status_code=409,
            detail=f"id_type cannot change from {existing_id_type!r} once a resource exists; create a new resource and copy the records",
        )


# ── views ────────────────────────────────────────────────────────────────────


def resource_view(item: Any) -> dict[str, Any]:
    """A resource as the API reports it. ``indexes`` is a list even for a resource saved before indexes existed."""
    out = dump(item)
    out["indexes"] = out.get("indexes") or []
    return out


KINDS: list[dict[str, Any]] = [
    {"path": "schemas", "model": SchemaDef, "body": SchemaBody, "validate": validate_schema},
    {"path": "transformers", "model": TransformerDef, "body": TransformerBody, "validate": validate_transformer_body},
    {
        "path": "resources",
        "model": Resource,
        "body": ResourceBody,
        "view": resource_view,
        "validate": validate_resource,
        "on_create": refuse_integer_keys,
    },
]


def _register(r: Router, platform: Tablo, kind: dict[str, Any]) -> None:
    path = kind["path"]
    model = kind["model"]
    body_model = kind["body"]
    view: Callable[[Any], dict[str, Any]] = kind.get("view", dump)
    validate: Callable[..., Awaitable[dict[str, Any]]] = kind["validate"]
    tag = path.replace("-", " ")
    base = f"/{path}"

    async def lookup(key: str):
        item = await model.get_or_none(name=key)
        if item is None:
            raise HTTPException(status_code=404, detail=f"no {path[:-1]} {key!r}")
        return item

    async def list_items(ctx: HttpContext):
        items = await model.all()
        if path == "resources" and not restoring(ctx):
            # The tables behind knowledge bases look after themselves.
            items = [item for item in items if KNOWLEDGE_TAG not in (item.tags or [])]
        return {"data": [view(item) for item in items]}

    async def create_item(ctx: HttpContext, payload):
        migration = None
        provision_table = model is Resource and bool(getattr(payload, "provision_table", True))
        data = await validate(platform, payload)
        if kind.get("on_create") and not restoring(ctx):
            kind["on_create"](data)
        if await model.filter(name=data["name"]).exists():
            raise HTTPException(status_code=409, detail=f"{path[:-1]} already exists")
        item = await model.create(**data)
        await changed(ctx, f"{path}.created", item.name)
        if model is Resource:
            if provision_table:
                try:
                    state = await platform.state()
                    migration = await table_schema.apply(
                        await state.source(),
                        ResourceSpec.from_model(item),
                        actor=actor(ctx),
                        origin="studio",
                    )
                except table_schema.SchemaError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
            await cdc.apply(platform)
        result = view(item)
        if migration is not None:
            result["migration"] = {"id": migration.id, "number": migration.number}
        return created(result)

    async def get_item(ctx: HttpContext, key: str):
        return view(await lookup(key))

    async def replace_item(ctx: HttpContext, key: str, payload):
        item = await lookup(key)
        data = await validate(platform, payload)
        if model is Resource:
            keep_key_type(item.id_type, data, payload)
        before = {field: getattr(item, field) for field in data} if model is Resource else None
        for field, value in data.items():
            setattr(item, field, value)
        migration = None
        if model is Resource and bool(getattr(payload, "apply_schema", True)):
            # the table is changed first: when it can't be, the definition is not saved either
            try:
                state = await platform.state()
                source = await state.source()
                spec = ResourceSpec.from_model(item)
                report = await table_schema.status(source, spec)
                wanted = [change for change in report["changes"] if change["safe"] or getattr(payload, "confirm", None) == item.name]
                risky = [change for change in report["changes"] if not change["safe"]]
                if risky and getattr(payload, "confirm", None) != item.name:
                    raise HTTPException(status_code=409, detail={"error": "confirm_required", "message": f"This change deletes or rewrites data. Send confirm: {item.name!r} to go ahead.", "confirm": item.name, "changes": risky})
                if wanted:
                    migration = await table_schema.apply(
                        source,
                        spec,
                        select=[change["id"] for change in wanted],
                        allow_destructive=True,
                        actor=actor(ctx),
                        origin="studio",
                        before=before,
                    )
            except table_schema.SchemaError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        await item.save()
        await changed(ctx, f"{path}.updated", key)
        if model is Resource:
            await cdc.apply(platform)
        result = view(item)
        if model is Resource and migration is not None:
            result["migration"] = {"id": migration.id, "number": migration.number}
        return result

    async def delete_item(ctx: HttpContext, key: str):
        item = await lookup(key)
        await item.delete()
        await changed(ctx, f"{path}.deleted", key)
        if model is Resource:
            await cdc.apply(platform, removed=[item.table or item.name])
        return no_content()

    r.get(
        base,
        handler=list_items,
        auth=MANAGE,
        tags=[tag],
        name=f"{path}.list",
        summary=f"List {tag}",
    )
    r.post(
        base,
        handler=create_item,
        auth=MANAGE,
        tags=[tag],
        name=f"{path}.create",
        request_model=body_model,
        summary=f"Create {tag[:-1]}",
    )
    r.get(
        f"{base}/{{key}}",
        handler=get_item,
        auth=MANAGE,
        tags=[tag],
        name=f"{path}.get",
        summary=f"Get {tag[:-1]}",
    )
    r.put(
        f"{base}/{{key}}",
        handler=replace_item,
        auth=MANAGE,
        tags=[tag],
        name=f"{path}.replace",
        request_model=body_model,
        summary=f"Replace {tag[:-1]}",
    )
    r.delete(
        f"{base}/{{key}}",
        handler=delete_item,
        auth=MANAGE,
        tags=[tag],
        name=f"{path}.delete",
        summary=f"Delete {tag[:-1]}",
    )


def register(r: Router, platform: Tablo) -> None:
    for kind in KINDS:
        _register(r, platform, kind)
