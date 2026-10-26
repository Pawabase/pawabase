"""CRUD for every kind of definition, validated before it is stored.

Each kind gets the same five routes under
``/platform/v1/envs/{env}/<kind>``: list, create, get, replace,
delete. What differs is the request model and the validation. A policy that
does not parse, a flow that references a missing block, or a cron expression
that does not compile is refused with a 422 that says why, rather than being
stored and failing later.
"""

from __future__ import annotations

import copy
import re
import secrets as token_source
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from pawabase_server.core.ids import is_ulid, new_ulid
from pawabase_server.core.schemas import SchemaError, validate_fields
from pawabase_server.core.transformers import TransformerError, validate_transformer
from pawabase_server.data import cdc, schema as table_schema
from pawabase_server.data import indexes as declared_indexes
from pawabase_server.data.store import ResourceSpec
from pawabase_server.data.sql import SqlError
from pawabase_server.db.models import (
    Branch,
    Bucket,
    EventSubscription,
    Flow,
    InboundHook,
    MailTemplate,
    PolicyDef,
    Resource,
    RouteDef,
    Schedule,
    SchemaDef,
    TransformerDef,
    WebhookEndpoint,
)
from pawabase_server.environments.releases import DEFINITIONS, snapshot_environment
from pawabase_server.flows import validate_flow
from pawabase_server.infra.storage import transform as storage_transform
from pawabase_server.platform import Platform
from pawabase_server.policies import PolicyEngine, PolicyError, validate_condition
from pawabase_server.projects import quotas
from pawabase_server.routes.common import (
    MANAGE,
    NAME_PATTERN,
    audit,
    changed,
    dump,
    get_environment,
    actor,
)

RESERVED_RESOURCE_NAMES = {"docs", "openapi.json", "x", "rpc", "health", "internal", "platform"}
ROUTE_PATH = re.compile(r"^(/[A-Za-z0-9_.\-]+|/\{[A-Za-z_][A-Za-z0-9_]*(:path)?\})+$")


def _invalid(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


# ── request models ───────────────────────────────────────────────────────────


class SchemaBody(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,62}$")
    description: str = ""
    fields: list[dict[str, Any]] = Field(default_factory=list)


class TransformerBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    definition: dict[str, Any]


class PolicyBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    condition: Any


class OperationSettings(BaseModel):
    enabled: bool = False
    policy: Any = None


class ResourceBody(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    description: str = ""
    table: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
    primary_key: str = Field(default="id", pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
    id_type: Literal["ulid", "uuid", "integer"] = "ulid"
    fields: list[dict[str, Any]] = Field(default_factory=list)
    operations: dict[Literal["list", "get", "create", "update", "delete"], OperationSettings] = (
        Field(default_factory=dict)
    )
    relations: list[dict[str, Any]] = Field(default_factory=list)
    transformer: Any = None
    cache_ttl: int = Field(default=0, ge=0, le=86400)
    rate_limit: dict[str, int] = Field(default_factory=dict)
    events: bool = True
    realtime: bool = False
    #: Announce changes made outside the API too (needs PostgreSQL or SQLite).
    capture: bool = False
    timestamps: bool = True
    owner_field: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
    #: Declared indexes: ``[{"name", "columns", "unique", "where", "method"}]``.
    #: ``null`` is what a resource saved before indexes existed reports; it means none.
    indexes: list[dict[str, Any]] | None = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    #: The Table editor sets this so creation produces an applied create-table migration.
    provision_table: bool = False
    #: The Studio table editor sets this to reconcile the saved definition immediately.
    apply_schema: bool = False


class RouteBody(BaseModel):
    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "POST"
    path: str
    name: str = ""
    description: str = ""
    policy: Any = None
    input_fields: list[dict[str, Any]] | None = None
    input_schema: str | None = None
    response_schema: str | None = None
    transformer: Any = None
    handler_type: Literal["flow", "function"] = "flow"
    handler: str = Field(min_length=1)
    rate_limit: dict[str, int] = Field(default_factory=dict)
    cache_ttl: int = Field(default=0, ge=0, le=86400)
    tags: list[str] = Field(default_factory=list)
    enabled: bool = True


class FlowBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    definition: dict[str, Any]
    enabled: bool = True
    timeout: float = Field(default=60.0, gt=0, le=900)
    record_runs: bool = True


class BucketBody(BaseModel):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    description: str = ""
    public: bool = False
    read_policy: Any = None
    write_policy: Any = None
    accepts: list[str] = Field(default_factory=list)
    max_bytes: int = Field(default=0, ge=0)
    signed_uploads: bool = True
    signed_downloads: bool = False
    #: Who may list, replace and delete. Unset follows ``read_policy`` (list) and ``write_policy`` (replace, delete).
    list_policy: Any = None
    update_policy: Any = None
    delete_policy: Any = None
    #: Delivery transformation settings; see ``infra/storage/transform.py``. ``{}`` is the defaults.
    transforms: dict[str, Any] = Field(default_factory=dict)
    #: ``max-age`` seconds for objects the gateway serves; 0 revalidates every time.
    cache_max_age: int = Field(default=0, ge=0, le=365 * 24 * 3600)


class MailTemplateBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    subject: str = ""
    preheader: str = Field(default="", max_length=255)
    html: str = ""
    text: str = ""
    #: The visual editor's document for the published version; ``None`` for templates written as HTML.
    design: Any = None
    #: Unpublished edits: ``{subject, preheader, html, text, design, saved_at}``.
    draft: dict[str, Any] | None = None
    status: Literal["draft", "published", "archived"] = "published"
    category: str = Field(default="", max_length=32)
    tags: list[str] = Field(default_factory=list)
    folder: str = Field(default="", max_length=64)
    favorite: bool = False
    #: ``[{name, description, sample}]``: the values the template reads.
    variables: list[dict[str, Any]] = Field(default_factory=list)


class SubscriptionBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    event: str = Field(min_length=1, max_length=128)
    target_type: Literal["flow", "function", "realtime"]
    target: str = ""
    condition: Any = None
    enabled: bool = True


class WebhookBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    url: str = Field(pattern=r"^https?://")
    events: list[str] = Field(default_factory=lambda: ["*"])
    headers: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True
    max_attempts: int = Field(default=5, ge=1, le=10)
    secret: str | None = Field(default=None, min_length=16)


class InboundHookBody(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    name: str = ""
    description: str = ""
    verification: Literal[
        "none", "hmac-sha256", "hmac-sha512", "hmac-sha256-ts", "pawabase", "token"
    ] = "hmac-sha256"
    signature_header: str = "x-signature"
    target_type: Literal["event", "flow"] = "event"
    target: str = Field(min_length=1)
    enabled: bool = True
    secret: str | None = Field(default=None, min_length=16)


class ScheduleBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    cron: str | None = None
    interval_seconds: int | None = Field(default=None, ge=10)
    target_type: Literal["flow", "function", "event"]
    target: str = Field(min_length=1)
    payload: Any = None
    enabled: bool = True
    timezone: str | None = None
    overlap: Literal["allow", "skip"] = "allow"
    catch_up: bool = False


# ── validation ───────────────────────────────────────────────────────────────


def _check_policy_ref(engine: PolicyEngine, ref: Any, where: str) -> None:
    if ref is None:
        return
    try:
        engine.resolve_ref(ref)
    except PolicyError as exc:
        raise _invalid(f"{where}: {exc}") from exc


async def _engine(platform: Platform, env: str) -> PolicyEngine:
    return (await platform.state(env)).engine


async def validate_schema(platform, env, body: SchemaBody) -> dict[str, Any]:
    try:
        validate_fields(body.fields)
    except SchemaError as exc:
        raise _invalid(str(exc)) from exc
    return {"name": body.name, "description": body.description, "fields_": body.fields}


async def validate_transformer_body(platform, env, body: TransformerBody) -> dict[str, Any]:
    try:
        validate_transformer(body.definition)
    except TransformerError as exc:
        raise _invalid(str(exc)) from exc
    return body.model_dump()


async def validate_policy(platform, env, body: PolicyBody) -> dict[str, Any]:
    try:
        validate_condition(body.condition)
    except PolicyError as exc:
        raise _invalid(str(exc)) from exc
    return body.model_dump()


async def validate_resource(platform, env, body: ResourceBody) -> dict[str, Any]:
    if body.name in RESERVED_RESOURCE_NAMES:
        raise _invalid(f"{body.name!r} is reserved")
    try:
        validate_fields(body.fields)
    except SchemaError as exc:
        raise _invalid(str(exc)) from exc
    engine = await _engine(platform, env)
    for operation, settings in body.operations.items():
        _check_policy_ref(engine, settings.policy, f"operations.{operation}.policy")
    if isinstance(body.transformer, dict):
        try:
            validate_transformer(body.transformer)
        except TransformerError as exc:
            raise _invalid(f"transformer: {exc}") from exc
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
    try:
        dialect = (await (await platform.state(env)).source()).dialect
    except Exception:  # an environment whose database cannot be reached still accepts a definition
        dialect = None
    if body.capture and dialect is not None and not cdc.supported(dialect):
        raise _invalid(
            f"capture: changes cannot be captured on {dialect} (PostgreSQL and SQLite only)"
        )
    try:
        declared = declared_indexes.clean(body.indexes or [], names, dialect=dialect)
    except SqlError as exc:
        raise _invalid(f"indexes: {exc}") from exc
    data = body.model_dump(exclude={"provision_table", "apply_schema"})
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


async def validate_route(platform, env, body: RouteBody) -> dict[str, Any]:
    if not ROUTE_PATH.match(body.path):
        raise _invalid("path must look like /orders/{id}/pay")
    state = await platform.state(env)
    _check_policy_ref(state.engine, body.policy, "policy")
    if body.input_fields:
        try:
            validate_fields(body.input_fields)
        except SchemaError as exc:
            raise _invalid(f"input_fields: {exc}") from exc
    for label, schema in (
        ("input_schema", body.input_schema),
        ("response_schema", body.response_schema),
    ):
        if schema and schema not in state.schemas:
            raise _invalid(f"{label}: no schema {schema!r}")
    from pawabase_server.compiler.build import shadows_resource

    if shadows_resource(body.path, state.resources):
        raise _invalid(
            "the path would shadow a resource's own routes (/<resource> or /<resource>/{id})"
        )
    return body.model_dump()


async def validate_flow_body(platform, env, body: FlowBody) -> dict[str, Any]:
    problems = validate_flow(body.definition)
    if problems:
        raise HTTPException(
            status_code=422, detail={"message": "the flow cannot run", "problems": problems}
        )
    return body.model_dump()


async def validate_bucket(platform, env, body: BucketBody) -> dict[str, Any]:
    engine = await _engine(platform, env)
    for label in ("read_policy", "write_policy", "list_policy", "update_policy", "delete_policy"):
        value = getattr(body, label)
        _check_policy_ref(engine, value, label)
        if value is not None and engine.resolve_ref(value).handler is not None:
            raise _invalid(f"{label}: bucket policies are JSON conditions")
    try:
        transforms = storage_transform.validate_settings(body.transforms)
    except ValueError as exc:
        raise _invalid(f"transforms: {exc}") from exc
    return {**body.model_dump(), "transforms": transforms}


async def validate_mail_template(platform, env, body: MailTemplateBody) -> dict[str, Any]:
    from jinja2 import TemplateSyntaxError

    from pawabase_server.infra.mail import _jinja

    draft = body.draft or {}
    for label in ("subject", "preheader", "html", "text"):
        for where, source in (("", getattr(body, label)), ("draft ", draft.get(label) or "")):
            try:
                _jinja.parse(source)
            except TemplateSyntaxError as exc:
                raise _invalid(f"{where}{label}: {exc}") from exc
    return body.model_dump()


async def validate_subscription(platform, env, body: SubscriptionBody) -> dict[str, Any]:
    if body.condition is not None:
        try:
            validate_condition(body.condition)
        except PolicyError as exc:
            raise _invalid(f"condition: {exc}") from exc
    if body.target_type in ("flow", "function") and not body.target:
        raise _invalid("target names the flow or function")
    return body.model_dump()


async def validate_webhook(platform, env, body: WebhookBody) -> dict[str, Any]:
    data = body.model_dump(exclude={"secret"})
    secret = body.secret or f"whsec_{token_source.token_urlsafe(24)}"
    data["secret_ciphertext"] = platform.box.seal(secret, env)
    data["_reveal"] = {"secret": secret} if body.secret is None else {}
    return data


async def validate_inbound(platform, env, body: InboundHookBody) -> dict[str, Any]:
    data = body.model_dump(exclude={"secret"})
    data["name"] = body.name or body.slug
    data["_reveal"] = {}
    if body.verification != "none":
        secret = body.secret or token_source.token_urlsafe(24)
        data["secret_ciphertext"] = platform.box.seal(secret, env)
        if body.secret is None:
            data["_reveal"] = {"secret": secret}
    return data


async def validate_schedule(platform, env, body: ScheduleBody) -> dict[str, Any]:
    if bool(body.cron) == bool(body.interval_seconds):
        raise _invalid("give exactly one of cron or interval_seconds")
    if body.cron:
        from sillo.work.scheduler import CronTrigger

        try:
            CronTrigger(body.cron, timezone=body.timezone or None)
        except Exception as exc:
            raise _invalid(f"cron: {exc}") from exc
    elif body.timezone:
        raise _invalid("timezone applies to a cron schedule")
    return body.model_dump()


# ── views ────────────────────────────────────────────────────────────────────


def secret_free(item: Any) -> dict[str, Any]:
    return dump(item, exclude=("secret_ciphertext",))


def resource_view(item: Any) -> dict[str, Any]:
    """A resource as the API reports it. ``indexes`` is a list even for a resource saved before indexes existed."""
    out = dump(item)
    out["indexes"] = out.get("indexes") or []
    return out


KINDS: list[dict[str, Any]] = [
    {"path": "schemas", "model": SchemaDef, "body": SchemaBody, "validate": validate_schema},
    {
        "path": "transformers",
        "model": TransformerDef,
        "body": TransformerBody,
        "validate": validate_transformer_body,
    },
    {"path": "policies", "model": PolicyDef, "body": PolicyBody, "validate": validate_policy},
    {
        "path": "resources",
        "model": Resource,
        "body": ResourceBody,
        "view": resource_view,
        "validate": validate_resource,
        "on_create": refuse_integer_keys,
    },
    {
        "path": "routes",
        "model": RouteDef,
        "body": RouteBody,
        "validate": validate_route,
        "key": "id",
    },
    {"path": "flows", "model": Flow, "body": FlowBody, "validate": validate_flow_body},
    {
        "path": "buckets",
        "model": Bucket,
        "body": BucketBody,
        "validate": validate_bucket,
        "limit": "max_buckets",
    },
    {
        "path": "mail-templates",
        "model": MailTemplate,
        "body": MailTemplateBody,
        "validate": validate_mail_template,
    },
    {
        "path": "subscriptions",
        "model": EventSubscription,
        "body": SubscriptionBody,
        "validate": validate_subscription,
    },
    {
        "path": "webhooks",
        "model": WebhookEndpoint,
        "body": WebhookBody,
        "validate": validate_webhook,
        "view": secret_free,
        "limit": "max_webhooks",
    },
    {
        "path": "inbound-hooks",
        "model": InboundHook,
        "body": InboundHookBody,
        "validate": validate_inbound,
        "view": secret_free,
        "key": "slug",
        "limit": "max_inbound_hooks",
    },
    {
        "path": "schedules",
        "model": Schedule,
        "body": ScheduleBody,
        "validate": validate_schedule,
        "limit": "max_scheduled_jobs",
    },
]


def _register(r: Router, platform: Platform, kind: dict[str, Any]) -> None:
    path = kind["path"]
    model = kind["model"]
    body_model = kind["body"]
    key_field = kind.get("key", "name")
    view: Callable[[Any], dict[str, Any]] = kind.get("view", dump)
    validate: Callable[..., Awaitable[dict[str, Any]]] = kind["validate"]
    tag = path.replace("-", " ")
    base = f"/envs/{{env}}/{path}"

    snapshot_key = path.replace("-", "_")
    columns = DEFINITIONS[snapshot_key][1]

    async def working_branch(ctx: HttpContext, environment):
        """Return the checked-out branch, or ``None`` for live ``main``."""
        name = ctx.query_params.get("branch", "main")
        if name == "main":
            return None
        branch = await Branch.get_or_none(environment=environment, name=name)
        if branch is None:
            raise HTTPException(status_code=404, detail=f"branch {name!r} does not exist")
        if not branch.draft:
            branch.draft = await snapshot_environment(environment)
            await branch.save(update_fields=["draft"])
        return branch

    def draft_rows(branch: Branch) -> list[dict[str, Any]]:
        definitions = branch.draft.setdefault("definitions", {})
        return definitions.setdefault(snapshot_key, [])

    def draft_view(environment, row: dict[str, Any]) -> dict[str, Any]:
        # Constructing an unsaved model lets each definition keep its existing
        # public view shape while all data remains inside the branch snapshot.
        return view(model(environment=environment, **copy.deepcopy(row)))

    def row_matches(row: dict[str, Any], key: str) -> bool:
        if key_field == "id":
            return str(row.get("id")) == key
        if key_field == "slug":
            return str(row.get("slug")) == key
        return str(row.get("name")) == key

    async def record_branch_change(
        ctx: HttpContext, branch: Branch, action: str, target: str
    ) -> None:
        branch.changes = [
            *list(branch.changes or []),
            {"action": action, "target": target, "at": datetime.now(UTC).isoformat()},
        ]
        await branch.save(update_fields=["draft", "changes"])

    async def lookup(environment, key: str):
        value: Any = key
        if key_field == "id":
            if not is_ulid(key):
                raise HTTPException(status_code=404, detail="not found")
            value = key.upper()
        item = await model.get_or_none(environment=environment, **{key_field: value})
        if item is None:
            raise HTTPException(status_code=404, detail=f"no {path[:-1]} {key!r}")
        return item

    async def list_items(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        branch = await working_branch(ctx, environment)
        if branch is not None:
            return {"data": [draft_view(environment, row) for row in draft_rows(branch)]}
        return {"data": [view(item) for item in await model.filter(environment=environment)]}

    async def create_item(ctx: HttpContext, env: str, body):
        environment = await get_environment(env)
        branch = await working_branch(ctx, environment)
        provision_table = model is Resource and bool(getattr(body, "provision_table", False))
        data = await validate(platform, env, body)
        if kind.get("on_create"):
            kind["on_create"](data)
        reveal = data.pop("_reveal", {})
        natural = (
            {"slug": data["slug"]}
            if key_field == "slug"
            else (
                {"method": data["method"], "path": data["path"]}
                if model is RouteDef
                else {"name": data["name"]}
            )
        )
        if branch is not None:
            exists = any(
                (row.get("slug") == natural.get("slug"))
                if key_field == "slug"
                else (
                    (
                        row.get("method") == natural.get("method")
                        and row.get("path") == natural.get("path")
                    )
                    if model is RouteDef
                    else row.get("name") == natural.get("name")
                )
                for row in draft_rows(branch)
            )
            if exists:
                raise HTTPException(
                    status_code=409, detail=f"{path[:-1]} already exists in this branch"
                )
            row = {column: copy.deepcopy(data.get(column)) for column in columns if column in data}
            # Routes are addressed by id. A branch-only route gets one now, so it
            # can be edited or deleted in Studio; merging gives the live row its own.
            if key_field == "id":
                row["id"] = new_ulid()
            else:
                row.setdefault("id", None)
            draft_rows(branch).append(row)
            await record_branch_change(
                ctx, branch, f"{path}.created", str(getattr(body, key_field, data.get("name", "")))
            )
            await audit(
                ctx,
                f"branch.{path}.created",
                env=env,
                target=str(getattr(body, key_field, data.get("name", ""))),
                details={"branch": branch.name},
            )
            return created({**draft_view(environment, row), **reveal})
        if await model.filter(environment=environment, **natural).exists():
            raise HTTPException(status_code=409, detail=f"{path[:-1]} already exists")
        if kind.get("limit"):
            await quotas.check_count(await platform.state(env), kind["limit"])
        item = await model.create(environment=environment, **data)
        await changed(ctx, environment, f"{path}.created", str(getattr(item, key_field)))
        if model is Resource:
            if provision_table:
                try:
                    state = await platform.state(env)
                    migration = await table_schema.apply(
                        env,
                        await state.source(),
                        ResourceSpec.from_model(item),
                        actor=actor(ctx),
                        origin="studio",
                    )
                except table_schema.SchemaError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
            await cdc.apply(platform, env)
        result = {**view(item), **reveal}
        if model is Resource and provision_table and migration is not None:
            result["migration"] = {"id": migration.id, "number": migration.number}
        return created(result)

    async def get_item(ctx: HttpContext, env: str, key: str):
        environment = await get_environment(env)
        branch = await working_branch(ctx, environment)
        if branch is not None:
            row = next((item for item in draft_rows(branch) if row_matches(item, key)), None)
            if row is None:
                raise HTTPException(
                    status_code=404, detail=f"no {path[:-1]} {key!r} in branch {branch.name!r}"
                )
            return draft_view(environment, row)
        return view(await lookup(environment, key))

    async def replace_item(ctx: HttpContext, env: str, key: str, body):
        environment = await get_environment(env)
        branch = await working_branch(ctx, environment)
        if branch is not None:
            row = next((item for item in draft_rows(branch) if row_matches(item, key)), None)
            if row is None:
                raise HTTPException(
                    status_code=404, detail=f"no {path[:-1]} {key!r} in branch {branch.name!r}"
                )
            data = await validate(platform, env, body)
            if model is Resource:
                keep_key_type(row.get("id_type"), data, body)
            reveal = data.pop("_reveal", {})
            if model in (WebhookEndpoint, InboundHook) and getattr(body, "secret", None) is None:
                data.pop("secret_ciphertext", None)
                reveal = {}
            row.update(copy.deepcopy(data))
            await record_branch_change(ctx, branch, f"{path}.updated", key)
            await audit(
                ctx, f"branch.{path}.updated", env=env, target=key, details={"branch": branch.name}
            )
            return {**draft_view(environment, row), **reveal}
        item = await lookup(environment, key)
        data = await validate(platform, env, body)
        if model is Resource:
            keep_key_type(item.id_type, data, body)
        reveal = data.pop("_reveal", {})
        if model in (WebhookEndpoint, InboundHook) and getattr(body, "secret", None) is None:
            # Keep the existing secret unless a new one was given.
            data.pop("secret_ciphertext", None)
            reveal = {}
        for field, value in data.items():
            setattr(item, field, value)
        await item.save()
        await changed(ctx, environment, f"{path}.updated", key)
        migration = None
        if model is Resource:
            if bool(getattr(body, "apply_schema", False)):
                try:
                    state = await platform.state(env)
                    source = await state.source()
                    spec = ResourceSpec.from_model(item)
                    report = await table_schema.status(env, source, spec)
                    change_ids = [change["id"] for change in report["changes"]]
                    if change_ids:
                        migration = await table_schema.apply(
                            env,
                            source,
                            spec,
                            select=change_ids,
                            allow_destructive=True,
                            actor=actor(ctx),
                            origin="studio",
                        )
                except table_schema.SchemaError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
            await cdc.apply(platform, env)
        result = {**view(item), **reveal}
        if model is Resource and migration is not None:
            result["migration"] = {"id": migration.id, "number": migration.number}
        return result

    async def delete_item(ctx: HttpContext, env: str, key: str):
        environment = await get_environment(env)
        branch = await working_branch(ctx, environment)
        if branch is not None:
            rows = draft_rows(branch)
            index = next((i for i, item in enumerate(rows) if row_matches(item, key)), None)
            if index is None:
                raise HTTPException(
                    status_code=404, detail=f"no {path[:-1]} {key!r} in branch {branch.name!r}"
                )
            rows.pop(index)
            await record_branch_change(ctx, branch, f"{path}.deleted", key)
            await audit(
                ctx, f"branch.{path}.deleted", env=env, target=key, details={"branch": branch.name}
            )
            return no_content()
        item = await lookup(environment, key)
        await item.delete()
        await changed(ctx, environment, f"{path}.deleted", key)
        if model is Resource:
            await cdc.apply(platform, env, removed=[item.table or item.name])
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


def register(r: Router, platform: Platform) -> None:
    for kind in KINDS:
        _register(r, platform, kind)
