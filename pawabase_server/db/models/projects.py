"""Projects, and the database each one is bound to.

A **project** is the technical unit an application lives in: it owns environments and exactly one application database. Projects exist
independently of any user; who may manage one is the business of whatever administers the installation (the local command line, or
Pawabase Cloud's runtime agent). Application Auth is for the people who use the application, not for administering it.
"""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField


class Project(Model):
    """One application. ``id`` is a ULID, or the identifier a control plane (Pawabase Cloud) supplied, kept as it is.

    Attributes:
        slug: Unique in the installation; the name the command line uses.
        status: ``pending`` (registered, database not ready), ``ready``, ``failed`` or ``deleting``.
        origin: ``local`` (made here), ``cloud`` (made by a runtime agent) or ``legacy`` (made from environments that predate projects).
        external_ref: The control plane's own id for it, when that is not ``id``.
    """

    id = fields.CharField(max_length=64, primary_key=True)
    name = fields.CharField(max_length=120)
    slug = fields.CharField(max_length=63, unique=True)
    status = fields.CharField(max_length=16, default="pending")
    origin = fields.CharField(max_length=16, default="local")
    external_ref = fields.CharField(max_length=64, null=True)
    is_default = fields.BooleanField(default=False)
    details = AnyJSONField(default=dict)
    #: Versioned gateway entitlement, carried by the API-key cache rather than read per request.
    limits = AnyJSONField(default=dict)
    limits_version = fields.IntField(default=1)

    class Meta:
        table = "pb_projects"
        ordering = ["slug"]


class ProjectDatabaseBinding(Model):
    """The one primary application database of a project.

    ``connection_ref`` never holds a password in the clear: it is ``env:NAME`` (read from the process environment, managed outside
    Pawabase), ``secret://NAME`` is not used here, or ``enc:<sealed>``, the URL sealed with the installation's key. Environments of the
    project are separated by schema (PostgreSQL) or by file (SQLite) inside this database, never by another database.
    """

    id = ulid_pk()
    project = fields.OneToOneField(
        "models.Project", related_name="database", on_delete=fields.CASCADE
    )
    provider = fields.CharField(max_length=16, default="postgres")
    mode = fields.CharField(max_length=16, default="local")
    connection_ref = fields.TextField()
    status = fields.CharField(max_length=16, default="pending")
    last_checked_at = fields.DatetimeField(null=True)
    last_error = fields.CharField(max_length=500, null=True)
    #: Counts credential changes, so a connection pool built from the old one is not reused.
    generation = fields.IntField(default=1)

    class Meta:
        table = "pb_project_databases"


class AgentOperation(Model):
    """One operation a runtime agent was asked to perform, kept so a repeat of it is answered, not done twice.

    ``id`` is the control plane's operation id (its idempotency key). ``result`` is what was reported back.
    """

    id = fields.CharField(max_length=64, primary_key=True)
    kind = fields.CharField(max_length=48)
    project_id = fields.CharField(max_length=64, null=True, db_index=True)
    status = fields.CharField(max_length=16, default="running")
    attempts = fields.IntField(default=1)
    nonce = fields.CharField(max_length=64, null=True)
    result = AnyJSONField(default=dict)
    error = fields.CharField(max_length=500, null=True)

    class Meta:
        table = "pb_agent_operations"


class UsageCounter(Model):
    """A project's metered usage, where counting the source on every request would cost too much (see ``projects.quotas``).

    ``period`` is ``YYYY-MM`` for a monthly count (function invocations, flow runs) and empty for a gauge (stored bytes). A row exists
    only once a quota needed it; until then nothing is written. ``value`` is changed only by atomic increments.
    """

    id = ulid_pk()
    project_id = fields.CharField(max_length=64)
    metric = fields.CharField(max_length=48)
    period = fields.CharField(max_length=7, default="")
    value = fields.BigIntField(default=0)

    class Meta:
        table = "pb_usage_counters"
        unique_together = (("project_id", "metric", "period"),)


class AgentKey(Model):
    """An API key for the agent service (``pawabase-server agent key create``): how Pawabase Cloud, or an operator's tooling, calls it.

    The key is shown once, as ``pbag_<id>_<secret>``; only a hash of the secret is stored, so a lost key is replaced, not recovered.
    """

    id = ulid_pk()
    name = fields.CharField(max_length=120)
    secret_hash = fields.CharField(max_length=64)
    #: ``admin`` can change projects; ``read`` can only read them and the metrics.
    role = fields.CharField(max_length=16, default="admin")
    last_used_at = fields.DatetimeField(null=True)
    revoked_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_agent_keys"


class DatabaseConnector(Model):
    """A program the project's owner runs next to their own database, so Pawabase can use it without ever holding its credentials.

    The connector dials out to Pawabase over a WebSocket (``/connect/v1/tunnel``) and answers as a Postgres server, logging into the real
    database itself with the address only it knows. While it is connected, the process holding its tunnel listens on a local port;
    the project's binding (``connector:<id>``) resolves to that port and a per-connection secret. Only hashes of the enrollment token and
    the connector key are kept; the local secret is sealed with the installation's key.
    """

    id = ulid_pk()
    project = fields.ForeignKeyField(
        "models.Project", related_name="connectors", on_delete=fields.CASCADE
    )
    name = fields.CharField(max_length=80, default="connector")
    #: ``pending`` (made, not enrolled), ``offline`` (enrolled, not connected), ``online``, ``revoked``.
    status = fields.CharField(max_length=16, default="pending", db_index=True)
    enroll_hash = fields.CharField(max_length=64, null=True, db_index=True)
    enroll_expires_at = fields.DatetimeField(null=True)
    key_hash = fields.CharField(max_length=64, null=True)
    #: Where the tunnel is reachable while it is up: the host and port of the listener, the instance holding it, and its sealed secret.
    local_host = fields.CharField(max_length=64, null=True)
    local_port = fields.IntField(null=True)
    local_secret = fields.TextField(null=True)
    instance = fields.CharField(max_length=120, null=True)
    session = fields.CharField(max_length=26, null=True)
    version = fields.CharField(max_length=40, null=True)
    #: What the connector says about itself and the database it reached: os, arch, hostname, server_version, database, user.
    info = AnyJSONField(default=dict)
    last_error = fields.CharField(max_length=500, null=True)
    connected_at = fields.DatetimeField(null=True)
    last_seen_at = fields.DatetimeField(null=True)
    #: The project's binding before it was switched to this connector, restored when the connector is removed.
    previous_ref = fields.TextField(null=True)
    previous_mode = fields.CharField(max_length=16, null=True)
    created_at = fields.DatetimeField(auto_now_add=True)
    updated_at = fields.DatetimeField(auto_now=True)

    class Meta:
        table = "pb_database_connectors"
        ordering = ["-created_at"]


class ProjectPlatform(Model):
    """Where a project's platform data lives when it is not the installation's own database: a ``pawabase`` schema inside the
    project's database (its binding), holding its environments, definitions, users, keys and activity (``db.tenancy``).

    A project with no row here keeps everything in the installation's database, as every project did before. ``status`` is ``copying``
    while its rows are moved and ``ready`` once requests use it.
    """

    project_id = fields.CharField(max_length=64, primary_key=True)
    schema = fields.CharField(max_length=63, default="pawabase")
    status = fields.CharField(max_length=16, default="copying")
    moved_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_project_platforms"


class EnvironmentIndex(Model):
    """Which project an environment belongs to, by its full name: kept in the installation's database so a request naming an
    environment finds the database that holds it before reading anything else (``db.tenancy``)."""

    name = fields.CharField(max_length=128, primary_key=True)
    project_id = fields.CharField(max_length=64, db_index=True)

    class Meta:
        table = "pb_environment_index"


class KeyIndex(Model):
    """Which project an API key belongs to, by the key's hash: how a request with only a key finds its project's database."""

    key_hash = fields.CharField(max_length=128, primary_key=True)
    project_id = fields.CharField(max_length=64, db_index=True)

    class Meta:
        table = "pb_key_index"


class DatabaseBackup(Model):
    """One backup of a project's whole database, kept in the central backup bucket (``backup.central``).

    A registry model: it lives in the installation's own database, never inside the project's, so losing a project's database does not
    lose the list of its backups. The owner (the organisation the control plane says the project belongs to) is copied in when the
    backup is made, so the list still names the owner after the project is gone.
    """

    id = ulid_pk()
    project_id = fields.CharField(max_length=64, db_index=True)
    project_slug = fields.CharField(max_length=63, default="")
    project_name = fields.CharField(max_length=120, default="")
    #: The control plane's id, slug and name for the owning organisation (empty when it never said).
    owner_ref = fields.CharField(max_length=64, default="")
    owner_slug = fields.CharField(max_length=63, default="")
    owner_name = fields.CharField(max_length=120, default="")
    #: ``scheduled``, ``manual`` or ``before-restore``.
    trigger = fields.CharField(max_length=16, default="scheduled")
    note = fields.CharField(max_length=300, default="")
    #: ``running``, ``complete``, ``failed`` or ``deleted``.
    status = fields.CharField(max_length=12, default="running")
    storage_key = fields.CharField(max_length=400, default="")
    manifest_key = fields.CharField(max_length=400, default="")
    #: The dump's size, and the size of the (sealed) object in the bucket.
    dump_bytes = fields.BigIntField(default=0)
    stored_bytes = fields.BigIntField(default=0)
    #: SHA-256 of the stored object, so damage in the bucket is found.
    sha256 = fields.CharField(max_length=64, default="")
    encrypted = fields.BooleanField(default=True)
    schemas = AnyJSONField(default=list)
    #: Rows per ``schema.table`` when the dump was taken.
    counts = AnyJSONField(default=dict)
    pg_version = fields.CharField(max_length=40, default="")
    pawabase_version = fields.CharField(max_length=24, default="")
    error = fields.TextField(default="")
    started_at = fields.DatetimeField(null=True)
    finished_at = fields.DatetimeField(null=True)
    #: When it was last read back and test-restored, and ``ok`` or ``failed``.
    verified_at = fields.DatetimeField(null=True)
    verify_status = fields.CharField(max_length=12, default="")
    verify_detail = fields.TextField(default="")
    #: A pinned backup is never removed by retention.
    pinned = fields.BooleanField(default=False)

    class Meta:
        table = "pb_database_backups"
        ordering = ["-id"]


class DatabaseBackupLog(Model):
    """What happened to a project's database backups, one line each: taken, failed, checked, restored, removed, rescheduled.

    A registry model beside ``DatabaseBackup``. Kept apart from the backups themselves so a failed run, a restore or a change of
    schedule is still on record after the backup it concerned has been removed.
    """

    id = ulid_pk()
    project_id = fields.CharField(max_length=64, db_index=True)
    project_slug = fields.CharField(max_length=63, default="")
    owner_slug = fields.CharField(max_length=63, default="")
    backup_id = fields.CharField(max_length=26, default="")
    #: ``backup``, ``restore``, ``check``, ``cleanup`` or ``schedule``.
    kind = fields.CharField(max_length=12, default="backup")
    #: ``info``, ``ok``, ``warn`` or ``error``.
    level = fields.CharField(max_length=8, default="info")
    message = fields.CharField(max_length=400, default="")
    #: Who or what started it: ``schedule``, a person's email, or ``system``.
    actor = fields.CharField(max_length=120, default="system")
    detail = AnyJSONField(default=dict)

    class Meta:
        table = "pb_database_backup_logs"
        ordering = ["-id"]
