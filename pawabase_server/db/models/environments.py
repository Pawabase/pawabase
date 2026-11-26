"""Environments, and the credentials and secrets they own."""

from __future__ import annotations

from sillo.record import Model
from tortoise import fields

from pawabase_server.core.records import ulid_pk
from pawabase_server.db.fields import AnyJSONField


class Environment(Model):
    """An isolated stage of this runtime (``development``, ``production``…).

    Attributes:
        name: Unique.
        infra: The developer's infrastructure for this environment: database,
            Redis, storage, mail. Credentials are ``secret://NAME`` references.
        auth: Accounts configuration: token lifetimes, password rules, enabled
            providers (credentials again by secret reference), redirect URLs.
        settings: Everything else: CORS origins, public docs, rate limits.
        version: Bumped on every definition change, so compiled APIs, engines
            and caches know when to rebuild.
    """

    id = ulid_pk()
    #: The key every table in this runtime files this environment's data under (an ``env`` column, a Redis key, a bucket prefix). It stays
    #: unique across the runtime and never changes, which is why it is not the name people see: that is ``slug``, unique per project.
    name = fields.CharField(max_length=63, unique=True)
    project = fields.ForeignKeyField(
        "models.Project", related_name="environments", null=True, on_delete=fields.RESTRICT
    )
    #: The environment's name inside its project (``production``). Unique with the project; ``name`` equals it for the default project.
    slug = fields.CharField(max_length=63, null=True)
    #: The PostgreSQL schema holding this environment's tables in its project's database (the SQLite file's stem on SQLite).
    schema_name = fields.CharField(max_length=63, null=True)
    #: ``ready``, ``provisioning``, ``failed`` or ``deleting``. Null (rows from before projects) means ready.
    status = fields.CharField(max_length=16, null=True, default="ready")
    is_default = fields.BooleanField(default=False)
    infra = AnyJSONField(default=dict)
    auth = AnyJSONField(default=dict)
    settings = AnyJSONField(default=dict)
    version = fields.IntField(default=1)
    #: Deploy previews are ordinary isolated environments with an automatic
    #: expiry.  Infrastructure is deliberately never copied into one unless
    #: the caller supplies it explicitly.
    preview_source = fields.CharField(max_length=63, null=True)
    preview_expires_at = fields.DatetimeField(null=True)

    class Meta:
        table = "pb_environments"
        ordering = ["name"]
        unique_together = (("project", "slug"),)


class ApiKey(Model):
    """An API key of a project, reaching all of its environments or only some.

    The plaintext is shown once at creation. Only a SHA-256 hash is stored,
    computed with Sillo's :func:`sillo.auth.apikey.hash_api_key`.

    Attributes:
        project: The project the key belongs to. A request with the key may name the project (it must match) and an environment
            of it; naming none reaches the project's default environment.
        environments: Ids of the environments the key is limited to. Empty means every environment of the project.
        environment: Set on keys made before keys belonged to projects (each was then limited to that one environment, see
            ``environments``), and on a preview's keys, which go when the preview does. Never read to decide access.
        role: ``publishable`` (browser-safe, policies apply) or ``secret``
            (server-side, bypasses policies).
        prefix: The first characters of the key, so Studio can identify it.
        publishable_value: A publishable key's whole value, which is made to be public (it sits in browser code), so it can be
            shown again. Never set for a secret key, and empty on publishable keys made before 0054.
        scopes: Optional restrictions (``resource:read``, ``storage:*``…).
    """

    id = fields.UUIDField(primary_key=True)
    project = fields.ForeignKeyField(
        "models.Project", related_name="api_keys", null=True, on_delete=fields.CASCADE
    )
    environments = AnyJSONField(default=list)
    environment = fields.ForeignKeyField(
        "models.Environment", related_name="keys", null=True, on_delete=fields.CASCADE
    )
    name = fields.CharField(max_length=200)
    role = fields.CharField(max_length=20, default="publishable")
    prefix = fields.CharField(max_length=24)
    key_hash = fields.CharField(max_length=128, unique=True, db_index=True)
    publishable_value = fields.CharField(max_length=128, null=True)
    scopes = AnyJSONField(default=list)
    #: CIDRs and route rules evaluated by the public gateway before proxying.
    #: An empty list means unrestricted for backwards compatibility.
    allowed_ips = AnyJSONField(default=list)
    allowed_routes = AnyJSONField(default=list)
    expires_at = fields.DatetimeField(null=True)
    revoked_at = fields.DatetimeField(null=True)
    last_used_at = fields.DatetimeField(null=True)
    use_count = fields.IntField(default=0)
    created_by = fields.CharField(max_length=255, null=True)

    class Meta:
        table = "pb_api_keys"


class Secret(Model):
    """An encrypted configuration value. Its plaintext never leaves the API."""

    id = ulid_pk()
    environment = fields.ForeignKeyField(
        "models.Environment", related_name="secrets", on_delete=fields.CASCADE
    )
    name = fields.CharField(max_length=128)
    ciphertext = fields.TextField()
    description = fields.TextField(default="")
    updated_by = fields.CharField(max_length=255, null=True)
    #: The value this one replaced, kept so a bad rotation can be undone.
    previous_ciphertext = fields.TextField(null=True)
    version = fields.IntField(default=1)
    rotated_at = fields.DatetimeField(null=True)
    #: A reminder, not a job: a secret older than this is shown as due for rotation.
    rotate_every_days = fields.IntField(null=True)

    class Meta:
        table = "pb_secrets"
        unique_together = (("environment", "name"),)
        ordering = ["name"]


class AuditEntry(Model):
    """What changed on the management plane."""

    id = ulid_pk()
    env = fields.CharField(max_length=63, null=True)
    actor = fields.CharField(max_length=255, null=True)
    action = fields.CharField(max_length=100)
    target = fields.CharField(max_length=255, default="")
    details = AnyJSONField(default=dict)

    class Meta:
        table = "pb_audit"
        ordering = ["-id"]
