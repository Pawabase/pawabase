"""CRUD for every kind of definition, validated before it is stored.

Each kind gets the same five routes under
``/platform/v1/envs/{env}/<kind>``: list, create, get, replace,
delete. What differs is the request model and the validation. A policy that
does not parse, a flow that references a missing block, or a cron expression
that does not compile is refused with a 422 that says why, rather than being
stored and failing later.
"""

from __future__ import annotations

import re
import secrets as token_source
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from pawabase_server.ai.agents import knowledge as agent_knowledge
from pawabase_server.ai.agents.connections import KEYLESS_SEARCH, MCP_AUTH, SEARCH_PROVIDERS
from pawabase_server.ai.agents.tools import NOTION_ACTIONS, TABLE_ACTIONS
from pawabase_server.ai.agents.tools.code import CODE_PROVIDERS
from pawabase_server.ai.providers import IMAGE_KINDS
from pawabase_server.core.ids import is_ulid
from pawabase_server.core.schemas import SchemaError, validate_fields
from pawabase_server.data import cdc
from pawabase_server.data import indexes as declared_indexes
from pawabase_server.data import schema as table_schema
from pawabase_server.data import search as resource_search
from pawabase_server.data.sql import SqlError
from pawabase_server.data.store import ResourceSpec
from pawabase_server.db.models import (
    Agent,
    AiModel,
    AiProvider,
    Bucket,
    Connection,
    EventSubscription,
    Flow,
    InboundHook,
    KnowledgeBase,
    KnowledgeDocument,
    MailTemplate,
    PolicyDef,
    Resource,
    RouteDef,
    Schedule,
    SchemaDef,
    WebhookEndpoint,
)
from pawabase_server.db.models.agents import KNOWLEDGE_TAG
from pawabase_server.flows import validate_flow
from pawabase_server.infra.storage import transform as storage_transform
from pawabase_server.platform import Platform
from pawabase_server.policies import PolicyEngine, PolicyError, validate_condition
from pawabase_server.projects import quotas
from pawabase_server.routes.common import (
    MANAGE,
    NAME_PATTERN,
    actor,
    changed,
    dump,
    get_environment,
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


class PolicyBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    condition: Any


class SearchSettings(BaseModel):
    #: The text fields ``?q=`` on the list route matches against (see ``data/search.py``).
    fields: list[str] = Field(min_length=1, max_length=10)


class OperationSettings(BaseModel):
    enabled: bool = False
    policy: Any = None
    #: Full-text search configuration; only meaningful on ``list``.
    search: SearchSettings | None = None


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
    #: Labels to group and find flows by: trimmed, lower-case, no duplicates.
    tags: list[Annotated[str, Field(min_length=1, max_length=32)]] = Field(
        default_factory=list, max_length=20
    )

    @field_validator("tags")
    @classmethod
    def _tidy_tags(cls, value: list[str]) -> list[str]:
        tidy = [tag.strip().lower() for tag in value if tag.strip()]
        return list(dict.fromkeys(tidy))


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


class AgentBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    #: The chat model's alias.
    model: str = Field(min_length=1)
    instructions: str = Field(default="", max_length=50_000)
    tools: list[dict[str, Any]] = Field(default_factory=list, max_length=50)
    knowledge: list[str] = Field(default_factory=list)
    #: Who may run it.
    policy: Any = "service"
    #: ``caller`` holds its tools to the rules of whoever asked; ``service`` trusts them.
    run_as: Literal["caller", "service"] = "caller"
    #: Who may approve its calls, besides whoever started the run.
    approval_policy: Any = None
    limits: dict[str, Any] = Field(default_factory=dict)
    params: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class KnowledgeBaseBody(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,59}$")
    description: str = ""
    embedding_model: str = Field(min_length=1)
    #: Who may search it.
    policy: Any = "service"
    chunk_size: int = Field(default=1200, ge=200, le=8000)
    chunk_overlap: int = Field(default=150, ge=0, le=2000)


class AgentConnectionBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    kind: Literal["web_search", "notion", "mcp"]
    config: dict[str, Any] = Field(default_factory=dict)
    #: The name of the environment secret that holds its key, never the key.
    secret: str = Field(default="", max_length=128)
    enabled: bool = True


async def _check_tool(
    platform, env, state, engine, spec: dict[str, Any], where: str, model_kind: str = ""
) -> None:
    kind = spec.get("kind")
    if spec.get("approval") not in (None, "auto", "ask"):
        raise _invalid(f"{where}: approval must be auto or ask")
    _check_policy_ref(engine, spec.get("policy"), f"{where} policy")
    if kind == "table":
        if spec.get("resource") not in state.resources:
            raise _invalid(f"{where}: no table {spec.get('resource')!r}")
        unknown = set(spec.get("actions") or []) - set(TABLE_ACTIONS)
        if unknown:
            raise _invalid(f"{where}: a table can't {', '.join(sorted(unknown))}")
    elif kind == "flow":
        if spec.get("flow") not in state.flows:
            raise _invalid(f"{where}: no flow {spec.get('flow')!r}")
    elif kind == "web_search" and spec.get("provider") in ("model", "duckduckgo"):
        pass  # no key, so no connection
    elif kind in ("web_search", "notion", "mcp"):
        connection = await Connection.get_or_none(
            environment_id=state.environment.id, name=spec.get("connection")
        )
        if connection is None:
            raise _invalid(f"{where}: no connection {spec.get('connection')!r}")
        if connection.kind != kind:
            raise _invalid(
                f"{where}: {connection.name} is a {connection.kind} connection, not {kind}"
            )
        unknown = (
            set(spec.get("actions") or []) - set(NOTION_ACTIONS) if kind == "notion" else set()
        )
        if unknown:
            raise _invalid(f"{where}: Notion can't {', '.join(sorted(unknown))}")
    elif kind == "agent":
        if not await Agent.filter(
            environment_id=state.environment.id, name=spec.get("agent")
        ).exists():
            raise _invalid(f"{where}: no agent {spec.get('agent')!r}")
    elif kind == "code":
        if model_kind not in CODE_PROVIDERS:
            raise _invalid(
                f"{where}: running code needs an Anthropic or Google model; this agent's model can't"
            )
    elif kind == "image":
        provider = await AiProvider.get_or_none(env=env, name=spec.get("provider"))
        if provider is None:
            raise _invalid(f"{where}: no provider {spec.get('provider')!r}")
        if provider.kind not in IMAGE_KINDS:
            raise _invalid(f"{where}: images can be made with an OpenAI or Google Gemini provider")
        if not str(spec.get("model") or "").strip():
            raise _invalid(f"{where}: name the image model, such as gpt-image-1")
    elif kind == "x_search":
        found = (
            await AiModel.filter(env=env, alias=spec.get("model"), kind="chat")
            .select_related("provider")
            .first()
        )
        if found is None or found.provider.kind != "xai":
            raise _invalid(f"{where}: searching X needs an xAI model; add one under Models")
    elif kind not in ("web_fetch", "tool_search"):
        raise _invalid(f"{where}: unknown tool kind {kind!r}")


async def validate_agent(platform, env, body: AgentBody) -> dict[str, Any]:
    state = await platform.state(env)
    chat = (
        await AiModel.filter(env=env, alias=body.model, kind="chat")
        .select_related("provider")
        .first()
    )
    if chat is None:
        raise _invalid(f"no chat model {body.model!r}")
    _check_policy_ref(state.engine, body.policy, "policy")
    _check_policy_ref(state.engine, body.approval_policy, "approval_policy")
    for index, spec in enumerate(body.tools):
        await _check_tool(
            platform, env, state, state.engine, spec, f"tool {index + 1}", chat.provider.kind
        )
    known = {b.name for b in await KnowledgeBase.filter(environment_id=state.environment.id)}
    missing = sorted(set(body.knowledge) - known)
    if missing:
        raise _invalid(f"no knowledge base {missing[0]!r}")
    for key in ("max_steps", "max_seconds", "max_tokens"):
        value = body.limits.get(key)
        if value is not None and (not isinstance(value, int) or value < 1):
            raise _invalid(f"{key} must be a whole number above zero")
    return body.model_dump()


async def validate_knowledge_base(platform, env, body: KnowledgeBaseBody) -> dict[str, Any]:
    state = await platform.state(env)
    if not await AiModel.filter(env=env, alias=body.embedding_model, kind="embedding").exists():
        raise _invalid(f"no embedding model {body.embedding_model!r}")
    _check_policy_ref(state.engine, body.policy, "policy")
    if body.chunk_overlap >= body.chunk_size:
        raise _invalid("chunk_overlap must be smaller than chunk_size")
    existing = await KnowledgeBase.get_or_none(environment_id=state.environment.id, name=body.name)
    if (
        existing is not None
        and existing.embedding_model != body.embedding_model
        and await KnowledgeDocument.filter(env=env, knowledge_base=body.name).exists()
    ):
        raise _invalid(
            "this base's documents were embedded with another model; make a new base to change it"
        )
    return body.model_dump()


async def validate_connection(platform, env, body: AgentConnectionBody) -> dict[str, Any]:
    if body.kind == "web_search" and body.config.get("provider") not in SEARCH_PROVIDERS:
        raise _invalid(f"choose a search provider: {', '.join(SEARCH_PROVIDERS)}")
    keyless = body.kind == "web_search" and body.config.get("provider") in KEYLESS_SEARCH
    if body.kind in ("web_search", "notion") and not body.secret and not keyless:
        raise _invalid("name the secret that holds its key")
    if body.kind == "mcp" and not str(body.config.get("url", "")).startswith(
        ("http://", "https://")
    ):
        raise _invalid("an MCP connection needs the server's http or https address")
    auth = body.config.get("auth")
    if auth is not None and auth not in MCP_AUTH:
        raise _invalid(f"auth must be one of {', '.join(MCP_AUTH)}")
    if auth == "basic" and not str(body.config.get("username") or "").strip():
        raise _invalid("signing in with a key and an email needs the email, as username")
    if auth == "header" and not str(body.config.get("header") or "").strip():
        raise _invalid("name the header the key goes in")
    if auth == "url" and ("{key}" not in str(body.config.get("url", "")) or not body.secret):
        raise _invalid("a key in the address needs {key} in the address and the secret that holds it")
    return body.model_dump()


async def forget_knowledge_base(platform, env, item: KnowledgeBase) -> None:
    await agent_knowledge.forget_base(platform, env, item)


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
        "path": "connections",
        "model": Connection,
        "body": AgentConnectionBody,
        "validate": validate_connection,
    },
    {
        "path": "knowledge-bases",
        "model": KnowledgeBase,
        "body": KnowledgeBaseBody,
        "validate": validate_knowledge_base,
        "on_delete": forget_knowledge_base,
    },
    {"path": "agents", "model": Agent, "body": AgentBody, "validate": validate_agent},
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
        items = await model.filter(environment=environment)
        if path == "resources":
            # The tables behind knowledge bases look after themselves.
            items = [item for item in items if KNOWLEDGE_TAG not in (item.tags or [])]
        return {"data": [view(item) for item in items]}

    async def create_item(ctx: HttpContext, env: str, body):
        environment = await get_environment(env)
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
        return view(await lookup(environment, key))

    async def replace_item(ctx: HttpContext, env: str, key: str, body):
        environment = await get_environment(env)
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
        item = await lookup(environment, key)
        if kind.get("on_delete"):
            await kind["on_delete"](platform, env, item)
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
