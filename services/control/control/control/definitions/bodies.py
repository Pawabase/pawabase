"""The request body of every kind of definition, as its owner's management API takes it.

control reads these to write definitions as code, compare them and copy them between environments; the owning service still validates what is
sent. A field added to a body there must be added here, or it is left out of code, versions and promotion.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, field_validator

NAME_PATTERN = r"^[a-z][a-z0-9_-]{0,62}$"
NAME = r"^[a-z][a-z0-9_-]{0,62}$"
Kind = Literal["public", "private", "presence", "protected", "ephemeral", "durable"]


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


class RoleBody(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_:-]{0,62}$")
    description: str = ""
    permissions: list[str] = Field(default_factory=list)


class RoleDefinition(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    permissions: list[str] = Field(default_factory=list)


class PermissionDefinition(BaseModel):
    description: str = Field(default="", max_length=500)


class MachineCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="service", description="`service` or `agent`")
    description: str = Field(default="", max_length=500)
    roles: list[str] = Field(default_factory=list, max_length=50)
    permissions: list[str] = Field(default_factory=list, max_length=200)
    org: str | None = Field(default=None, max_length=63)
    app_metadata: dict[str, Any] = Field(default_factory=dict)


class ProviderBody(BaseModel):
    name: str = Field(pattern=NAME)
    kind: str
    base_url: str = Field(default="", max_length=500)
    #: The provider's API key. Sealed on arrival and never returned.
    key: str = Field(default="", max_length=2000)


class ModelBody(BaseModel):
    alias: str = Field(pattern=NAME)
    provider: str
    upstream: str = Field(min_length=1, max_length=200)
    kind: str = "chat"
    description: str = Field(default="", max_length=300)
    policy: Any = "service"
    params: dict[str, Any] = Field(default_factory=dict)
    dimensions: int | None = Field(default=None, ge=1, le=16000)
    input_price: float | None = Field(default=None, ge=0)
    output_price: float | None = Field(default=None, ge=0)
    fallback: str | None = Field(default=None, pattern=NAME)
    enabled: bool = True


class DashboardBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    title: str = Field(default="", max_length=160)
    description: str = ""
    definition: dict[str, Any] = Field(default_factory=lambda: {"pages": []})
    enabled: bool = True


class AlarmBody(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = ""
    metric: str
    comparison: Literal["gt", "gte", "lt", "lte"] = "gt"
    threshold: float
    window_minutes: int = Field(default=5, ge=1, le=1440)
    breaches_needed: int = Field(default=1, ge=1, le=60)
    recipients: list[str] = Field(default_factory=list, max_length=20)
    enabled: bool = True
    renotify_minutes: int = Field(default=0, ge=0, le=10080)


class KitBody(BaseModel):
    brand: dict[str, Any] = Field(default_factory=dict)
    palettes: list[dict[str, Any]] = Field(default_factory=list)
    blocks: list[dict[str, Any]] = Field(default_factory=list)
    folders: list[str] = Field(default_factory=list)


class ChannelBody(BaseModel):
    pattern: str = Field(min_length=1, max_length=200)
    kind: Kind = "public"
    subscribe: str = Field(default="authenticated", max_length=64)
    publish: str = Field(default="authenticated", max_length=64)
    presence: bool = True
    history: int = Field(default=50, ge=0, le=1000)
    message_size_limit: int = Field(default=0, ge=0)
    publish_rate_limit: int = Field(default=0, ge=0)
    subscription_limit: int = Field(default=0, ge=0)
    retention_seconds: int = Field(default=0, ge=0)
    description: str = Field(default="", max_length=300)


class Component(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    source: Literal["gateway", "api", "auth", "realtime", "workers", "manual"] = "manual"
    description: str = Field(default="", max_length=200)


class PageBody(BaseModel):
    enabled: bool = False
    title: str = Field(default="Status", min_length=1, max_length=120)
    description: str = Field(default="", max_length=500)
    contact_url: str = Field(default="", max_length=500)
    components: list[Component] = Field(default_factory=list, max_length=30)
