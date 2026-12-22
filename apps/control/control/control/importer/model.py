"""What a source project holds, said the same way whichever platform it came from.

Readers fill these in; the converters and the copy read only these. Rows, users and files are not held here: there can be
millions, so a source streams them (see :class:`Source`).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Protocol

#: How sure a finding is: ``info`` (done, worth knowing), ``review`` (done, but check it), ``manual`` (not done: a person
#: has to do it in Pawabase).
Level = Literal["info", "review", "manual"]

#: The operations a rule is written for, in Pawabase's words.
OPERATIONS = ("list", "get", "create", "update", "delete")


class SourceError(ValueError):
    """The source can't be reached or read with what was given: the message says what to fix."""


@dataclass
class Finding:
    level: Level
    area: str  #: tables, rules, users, storage, auth, other
    subject: str  #: what it is about: a table, a policy, a bucket
    message: str
    source: str = ""  #: the original text (an SQL expression, a permission), when there is one


@dataclass
class Rule:
    """Who may do one operation, as a Pawabase condition, and where it came from."""

    condition: Any  #: True, False or a condition (see ``policies/engine.py``)
    exact: bool = True  #: False: the source said more than a condition can; the rule was locked
    source: str = ""
    note: str = ""


@dataclass
class Column:
    name: str
    source_type: str
    field: dict[str, Any]  #: the Pawabase field: ``{"name", "type", ...options}``
    nullable: bool = True
    #: What the column's values are: ``plain``, ``user`` (a user id: rewritten to the Pawabase user's id), or ``ref`` (an
    #: id of a row in ``ref_table``: rewritten when that table's keys are).
    holds: Literal["plain", "user", "ref"] = "plain"
    ref_table: str = ""
    #: Turns a stored value into the value written (Appwrite relationships carry whole documents).
    shape: Literal["value", "id", "ids"] = "value"
    #: The column's name in the source, when Pawabase had to name it differently.
    source: str = ""

    @property
    def read_from(self) -> str:
        return self.source or self.name


@dataclass
class Table:
    source_name: str  #: as the source names it (``public.posts``, or an Appwrite collection id)
    name: str  #: the resource's name in Pawabase
    table: str  #: the table in Pawabase's data database
    description: str = ""
    primary_key: str = "id"  #: the source's key column
    #: ``keep``: the source's UUID keys are kept. ``remap``: every key becomes a Pawabase id; the old one is kept in
    #: ``legacy_id``.
    keys: Literal["keep", "remap"] = "keep"
    legacy_type: str = "string"  #: the field type ``legacy_id`` gets when keys are remapped
    #: Whose ids the new keys are made from: the table itself, or ``users`` for a table keyed by the person
    #: (Supabase's ``profiles.id references auth.users``), so a row keeps the same id as its person.
    key_namespace: str = ""
    #: The source has no key: rows are numbered in a stable order instead.
    keyless: bool = False
    #: Fields the list route's ``?q=`` searches (Appwrite fulltext indexes).
    search: list[str] = field(default_factory=list)
    #: The source's key columns (one, several, or none).
    source_key: list[str] = field(default_factory=list)
    columns: list[Column] = field(default_factory=list)
    #: The source has these timestamp columns (they become Pawabase's ``created_at`` / ``updated_at``).
    created_column: str | None = None
    updated_column: str | None = None
    owner_field: str | None = None
    indexes: list[dict[str, Any]] = field(default_factory=list)
    relations: list[dict[str, Any]] = field(default_factory=list)
    rules: dict[str, Rule] = field(default_factory=dict)
    realtime: bool = False
    rows: int = 0
    #: Appwrite: per-document permissions are copied into these fields and read by the rules.
    acl: bool = False

    def column(self, name: str) -> Column | None:
        return next((c for c in self.columns if c.name == name), None)

    @property
    def namespace(self) -> str:
        return self.key_namespace or self.source_name


@dataclass
class Bucket:
    source_name: str
    name: str  #: Pawabase's bucket name (lower case, digits and dashes)
    public: bool = False
    max_bytes: int = 0
    accepts: list[str] = field(default_factory=list)
    rules: dict[str, Rule] = field(default_factory=dict)  #: read, write, list, update, delete
    files: int = 0
    bytes: int = 0


@dataclass
class FileItem:
    key: str  #: where it is in the source bucket
    target_key: str  #: where it goes (user ids in folder names rewritten)
    size: int = 0
    content_type: str = ""
    ref: str = ""  #: what the source needs to fetch it (Appwrite's file id)


@dataclass
class Snapshot:
    """Everything known about a source project once it has been read."""

    source: str  #: supabase | appwrite
    project: str  #: the source's own name for the project, for the record
    tables: list[Table] = field(default_factory=list)
    buckets: list[Bucket] = field(default_factory=list)
    #: Pawabase role names the rules and users need, with descriptions.
    roles: dict[str, str] = field(default_factory=dict)
    #: Pawabase ``auth`` settings read from the source (only what it said).
    auth: dict[str, Any] = field(default_factory=dict)
    #: OAuth client secrets by provider: set on the environment after the deploy (code never holds a credential), and
    #: never kept in the run's report.
    secrets: dict[str, str] = field(default_factory=dict)
    users: int = 0
    organizations: int = 0
    findings: list[Finding] = field(default_factory=list)

    def note(self, level: Level, area: str, subject: str, message: str, source: str = "") -> None:
        self.findings.append(Finding(level, area, subject, message, source))

    def table(self, source_name: str) -> Table | None:
        return next((t for t in self.tables if t.source_name == source_name), None)

    def summary(self) -> dict[str, Any]:
        files = sum(b.files for b in self.buckets)
        return {
            "source": self.source,
            "project": self.project,
            "tables": len(self.tables),
            "rows": sum(t.rows for t in self.tables),
            "users": self.users,
            "organizations": self.organizations,
            "buckets": len(self.buckets),
            "files": files,
            "bytes": sum(b.bytes for b in self.buckets),
            "rules": sum(len(t.rules) for t in self.tables)
            + sum(len(b.rules) for b in self.buckets),
            "rules_locked": sum(1 for t in self.tables for r in t.rules.values() if not r.exact)
            + sum(1 for b in self.buckets for r in b.rules.values() if not r.exact),
        }

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("secrets", None)  # never stored with the run's report
        return data

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Snapshot:
        tables = []
        for t in data.get("tables", []):
            t = dict(t)
            t["columns"] = [Column(**c) for c in t.get("columns", [])]
            t["rules"] = {k: Rule(**r) for k, r in (t.get("rules") or {}).items()}
            tables.append(Table(**t))
        buckets = []
        for b in data.get("buckets", []):
            b = dict(b)
            b["rules"] = {k: Rule(**r) for k, r in (b.get("rules") or {}).items()}
            buckets.append(Bucket(**b))
        return cls(
            source=data["source"],
            project=data.get("project", ""),
            tables=tables,
            buckets=buckets,
            roles=dict(data.get("roles") or {}),
            auth=dict(data.get("auth") or {}),
            users=int(data.get("users") or 0),
            organizations=int(data.get("organizations") or 0),
            findings=[Finding(**f) for f in data.get("findings", [])],
        )


@dataclass
class UserRecord:
    """One person, ready for ``identity/backup.restore`` (its ``users`` entry) once ``id`` is turned into a Pawabase id."""

    source_id: str
    email: str
    phone: str | None = None
    name: str = ""
    avatar_url: str | None = None
    password: str = (
        ""  #: a hash Pawabase can check (see ``passwords.py``), or "" when there is none
    )
    email_verified_at: str | None = None
    created_at: str | None = None
    last_login: str | None = None
    disabled: bool = False
    user_metadata: dict[str, Any] = field(default_factory=dict)
    app_metadata: dict[str, Any] = field(default_factory=dict)
    roles: list[str] = field(default_factory=list)
    identities: list[dict[str, Any]] = field(
        default_factory=list
    )  #: provider, subject, email, email_verified
    totp_secrets: list[dict[str, Any]] = field(
        default_factory=list
    )  #: secret (plain), friendly_name, confirmed_at


@dataclass
class OrgRecord:
    source_id: str
    name: str
    slug: str
    members: list[dict[str, Any]] = field(default_factory=list)  #: source user id, role
    metadata: dict[str, Any] = field(default_factory=dict)


class Source(Protocol):
    """A connected source project. Readers stream in batches so nothing large is held at once."""

    kind: str

    async def inspect(self) -> Snapshot: ...

    def rows(self, table: Table) -> AsyncIterator[list[dict[str, Any]]]: ...

    def users(self, snapshot: Snapshot) -> AsyncIterator[list[UserRecord]]: ...

    async def organizations(self) -> list[OrgRecord]: ...

    def files(self, bucket: Bucket, user_ids: dict[str, str]) -> AsyncIterator[list[FileItem]]: ...

    def download(self, bucket: Bucket, item: FileItem) -> AsyncIterator[bytes]: ...

    async def close(self) -> None: ...
