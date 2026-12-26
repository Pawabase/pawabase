"""What a definition of each kind may say. Tablo checks schemas, transformers and resources with these; the others, whose services
check them, are here because ``/schemas/v1`` publishes the JSON Schema of every kind."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from tablo.platform.http import NAME_PATTERN


class SchemaBody(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,62}$")
    description: str = ""
    fields: list[dict[str, Any]] = Field(default_factory=list)


class TransformerBody(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,62}$")
    description: str = ""
    #: Steps: ``omit``, ``pick``, ``set``, ``rename``, ``case`` (see ``definitions.transformers``).
    definition: dict[str, Any] = Field(default_factory=dict)


class PolicyBody(BaseModel):
    name: str = Field(pattern=NAME_PATTERN)
    description: str = ""
    condition: Any


class SearchSettings(BaseModel):
    #: The text fields ``?q=`` on the list route matches against (see ``engine/search.py``).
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
    #: Announce changes made outside the API too.
    capture: bool = False
    timestamps: bool = True
    owner_field: str | None = Field(default=None, pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
    #: Declared indexes: ``[{"name", "columns", "unique", "where", "method"}]``.
    #: ``null`` is what a resource saved before indexes existed reports; it means none.
    indexes: list[dict[str, Any]] | None = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    #: Saving a resource makes its table match (and records it in the history). Send ``false`` to save the definition alone.
    provision_table: bool = True
    apply_schema: bool = True
    #: The resource's name, required when the save would delete or rewrite data (dropping a column, narrowing a type).
    confirm: str | None = None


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
    #: Delivery transformation settings. ``{}`` is the defaults.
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
