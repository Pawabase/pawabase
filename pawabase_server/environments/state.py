"""An environment's definitions, loaded once per version.

Every definition change bumps ``Environment.version``. A request reads the
current version (one indexed query) and reuses the loaded
:class:`EnvironmentState`, including its policy engine and compiled API, until
the version moves. Several API instances therefore agree without any
invalidation messages.
"""

from __future__ import annotations

import asyncio
import hashlib
import time
import weakref
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

from sillo.exceptions import HTTPException
from tortoise.expressions import F

from pawabase_server.connectors import address as connectors
from pawabase_server.core import cluster, envvars
from pawabase_server.core.schemas import compile_schemas
from pawabase_server.data.source import DataSource
from pawabase_server.data.store import ResourceSpec, ResourceStore
from pawabase_server.db.models import (
    Bucket,
    CodeFile,
    Environment,
    EventSubscription,
    Flow,
    InboundHook,
    Integration,
    MailTemplate,
    PolicyDef,
    Project,
    ProjectDatabaseBinding,
    Resource,
    RouteDef,
    Schedule,
    SchemaDef,
    Secret,
    WebhookEndpoint,
)
from pawabase_server.policies import Policy, PolicyEngine, python_policies
from pawabase_server.projects.refs import RefError, resolve_ref

if TYPE_CHECKING:
    from pawabase_server.platform import Platform


def data_schema_name(env_name: str) -> str:
    """The Postgres schema an environment's resource tables live in on the shared default database."""
    return f"pb_{hashlib.sha256(env_name.encode()).hexdigest()[:12]}"


def project_data_url(base: str, schema: str) -> str:
    """An environment's address inside its project's database: its own schema (PostgreSQL), file (SQLite) or database prefix (MySQL).

    PostgreSQL: *base* with ``schema=<schema>``. SQLite: the ``{env}`` of *base* becomes the schema name, or, when *base* has none, *base*
    names a directory and the file is ``<schema>.db`` inside it.
    """
    if base.startswith(("postgres://", "postgresql://")):
        if "schema=" in base:
            return base
        return base + ("&" if "?" in base else "?") + f"schema={schema}"
    if base.startswith(("sqlite://", "sqlite:")):
        if "{env}" in base:
            return base.replace("{env}", schema)
        if base.endswith(".db") or base.endswith(".sqlite"):
            return base  # one file for the project; the schema name is not a file here
        return f"{base.rstrip('/')}/{schema}.db"
    return base.replace("{env}", schema)


def default_data_url(template: str, env_name: str) -> str:
    """The platform default data URL for one environment: the template filled in, with its own schema on Postgres."""
    # ``{project}`` from an older configuration names nothing now: drop it, with its separator.
    template = template.replace("{project}__", "").replace("{project}", "")
    url = template.replace("{env}", env_name)
    if url.startswith(("postgres://", "postgresql://")) and "schema=" not in url:
        # One shared Postgres database, one schema per environment (see ``data_schema_name``).
        url += ("&" if "?" in url else "?") + f"schema={data_schema_name(env_name)}"
    return url


@dataclass
class EnvironmentState:
    """Everything defined for one environment, at one version."""

    platform: Platform
    environment: Environment
    env_name: str
    version: int
    #: Set on a state served as ``/rest/<name>`` from a released version, else ``None`` (the live definitions).
    version_name: str | None = None
    #: Keeps a released version's cached values apart from the live ones.
    cache_scope: str | None = None
    resources: dict[str, Resource] = field(default_factory=dict)
    specs: dict[str, ResourceSpec] = field(default_factory=dict)
    routes: list[RouteDef] = field(default_factory=list)
    flows: dict[str, Flow] = field(default_factory=dict)
    schemas: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    transformers: dict[str, dict[str, Any]] = field(default_factory=dict)
    policies: dict[str, Policy] = field(default_factory=dict)
    buckets: dict[str, Bucket] = field(default_factory=dict)
    mail_templates: dict[str, MailTemplate] = field(default_factory=dict)
    subscriptions: list[EventSubscription] = field(default_factory=list)
    webhooks: list[WebhookEndpoint] = field(default_factory=list)
    inbound_hooks: dict[str, InboundHook] = field(default_factory=dict)
    #: Integrations installed here (``bachs``…), by key. Pawabase's own code serves them; the owner shapes only their config.
    integrations: dict[str, Integration] = field(default_factory=dict)
    schedules: list[Schedule] = field(default_factory=list)
    #: The environment's ``.pwa`` files, by name.
    code_files: dict[str, CodeFile] = field(default_factory=dict)
    secret_values: dict[str, str] = field(default_factory=dict)
    #: The project this environment belongs to, and the address of that project's database (resolved when the state was loaded).
    project_id: str | None = None
    project_slug: str | None = None
    #: The project's display name ("Sell4me"): what its emails and sign-in pages call it.
    project_name: str | None = None
    project_is_default: bool = True
    project_database: str | None = None
    #: The bucket the project's own storage lives in, when its control plane made one (the S3 credentials stay the deployment's).
    project_bucket: str | None = None
    #: The project's own S3 service, when its data lives on a server of its own (a dedicated project): endpoint, bucket, keys, certificate.
    project_storage: dict[str, Any] | None = None
    project_limits: dict[str, int] = field(default_factory=dict)
    project_limits_version: int = 1
    project_problem: str | None = None
    engine: PolicyEngine = field(default_factory=PolicyEngine)
    compiled_schemas: dict[str, Any] = field(default_factory=dict)
    schema_problems: list[str] = field(default_factory=list)
    _compiled: Any = None
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def key(self) -> str:
        return self.env_name

    @property
    def infra(self) -> dict[str, Any]:
        return self.environment.infra or {}

    @property
    def settings(self) -> dict[str, Any]:
        return self.environment.settings or {}

    # ── data ─────────────────────────────────────────────────────────────

    def database_url(self) -> str:
        """Where this environment's resource data lives.

        In order: ``<ENV>_DATA_URL`` from the process environment; the deprecated
        ``infra.database_url`` an older install stored on the environment (it wins over the project so that attaching an environment to
        a project never moves where its data is read from); the project's database binding, in the environment's own schema; the
        platform default (``PAWABASE_DEFAULT_DATA_URL``), one schema per environment.
        """
        own = self.platform.env_setting(self, "DATA_URL")
        if own:
            return own
        configured = self.infra.get("database_url")
        if configured:
            self.platform.deprecated(
                self.env_name,
                "infra.database_url",
                f"set {envvars.prefix_for(self.env_name)}_DATA_URL instead",
            )
            return self.platform.resolve_value(self, configured)
        if self.project_database:
            return project_data_url(self.project_database, self.data_schema())
        if self.project_problem:
            raise HTTPException(
                status_code=503,
                detail=f"this project's database cannot be reached: {self.project_problem}",
            )
        return default_data_url(self.platform.settings.default_data_url, self.env_name)

    def database_source(self) -> str:
        """Where the data database comes from: ``environment`` (a variable), ``project`` (its binding), ``stored`` (deprecated ``infra``)
        or ``default``."""
        if envvars.get(self.env_name, "DATA_URL"):
            return "environment"
        if self.infra.get("database_url"):
            return "stored"
        if self.project_database and not self.project_is_default:
            return "project"
        return "default"

    def data_schema(self) -> str:
        """The schema holding this environment's resource tables: the one recorded on the environment, else the legacy derived name."""
        return self.environment.schema_name or data_schema_name(self.env_name)

    def database_table(self, table: str) -> str:
        """The physical table name: the resource's own.

        Environments sharing the default Postgres database are kept apart by
        *schema* (``database_url`` points each at its own ``search_path``), not by
        renaming tables. A table keeps the name the developer gave it, so the SQL a
        function or a flow writes (``SELECT … FROM orders``) means the same thing in
        every database, whatever hosts it.
        """
        return table

    async def source(self) -> DataSource:
        return await self.platform.sources.get(
            self.platform.settings.tuned(self.database_url(), data=True), alias=self.env_name
        )

    def spec(self, name: str) -> ResourceSpec:
        spec = self.specs.get(name)
        if spec is None:
            raise HTTPException(status_code=404, detail=f"no resource {name!r}")
        return spec

    async def store(self, name: str) -> ResourceStore:
        spec = self.spec(name)
        return ResourceStore(
            await self.source(), replace(spec, table=self.database_table(spec.table))
        )

    # ── compiled API ─────────────────────────────────────────────────────

    async def compiled(self) -> Any:
        """The Sillo application serving this environment's data plane."""
        if self._compiled is None:
            async with self._lock:
                if self._compiled is None:
                    from pawabase_server.compiler.build import compile_environment

                    self._compiled = compile_environment(self)
        return self._compiled


async def attach_project(platform: Platform, state: EnvironmentState) -> None:
    """Note which project the environment belongs to and where that project's database is, from its binding.

    A binding that cannot be read is not an error here: the environment loads, and only a request that needs the data says why it cannot
    have it. Nothing is guessed in place of a project's database.
    """
    project_id = state.environment.project_id
    if not project_id:
        return
    state.project_id = project_id
    project = await Project.get_or_none(id=project_id)
    state.project_slug = project.slug if project else None
    state.project_name = project.name if project else None
    state.project_is_default = bool(project and project.is_default)
    if project is not None:
        storage = (project.details or {}).get("storage") or {}
        state.project_bucket = storage.get("bucket")
        if storage.get("endpoint") and storage.get("secret_key_sealed"):
            try:
                state.project_storage = {
                    "driver": "s3",
                    "endpoint": storage["endpoint"],
                    "bucket": storage.get("bucket", ""),
                    "region": storage.get("region") or "us-east-1",
                    "access_key": storage.get("access_key", ""),
                    "secret_key": platform.box.open(storage["secret_key_sealed"]),
                    "path_style": True,
                    "public_endpoint": "",
                    "prefix": "",
                    "ca_cert": storage.get("ca_cert") or "",
                }
            except Exception:  # noqa: BLE001 - a key that cannot be opened: storage says why when it is used
                state.project_problem = "the project's storage credentials cannot be opened with this installation's key"
        state.project_limits = dict(project.limits or {})
        state.project_limits_version = project.limits_version
    binding = await ProjectDatabaseBinding.get_or_none(project_id=project_id)
    if binding is None:
        return
    connector_id = connectors.connector_id_of(binding.connection_ref)
    if connector_id:
        # The owner's own database, through the connector they run next to it: reachable only while its tunnel is up.
        state.project_database, state.project_problem = await connectors.address(
            platform.box, connector_id
        )
        return
    try:
        state.project_database = resolve_ref(platform.box, binding.connection_ref)
    except RefError as exc:
        state.project_problem = str(exc)


async def load_state(platform: Platform, environment: Environment) -> EnvironmentState:
    """Read every definition of *environment*."""
    state = EnvironmentState(
        platform=platform,
        environment=environment,
        env_name=environment.name,
        version=environment.version,
    )
    env_id = environment.id
    (
        resources,
        routes,
        flows,
        schemas,
        policies,
        buckets,
        templates,
        subscriptions,
        webhooks,
        hooks,
        schedules,
        secrets,
        integrations,
        code_files,
    ) = await asyncio.gather(
        Resource.filter(environment_id=env_id).all(),
        RouteDef.filter(environment_id=env_id, enabled=True).all(),
        Flow.filter(environment_id=env_id).all(),
        SchemaDef.filter(environment_id=env_id).all(),
        PolicyDef.filter(environment_id=env_id).all(),
        Bucket.filter(environment_id=env_id).all(),
        MailTemplate.filter(environment_id=env_id).all(),
        EventSubscription.filter(environment_id=env_id, enabled=True).all(),
        WebhookEndpoint.filter(environment_id=env_id, enabled=True).all(),
        InboundHook.filter(environment_id=env_id).all(),
        Schedule.filter(environment_id=env_id).all(),
        Secret.filter(environment_id=env_id).all(),
        Integration.filter(environment_id=env_id).all(),
        CodeFile.filter(environment_id=env_id).all(),
    )
    state.resources = {r.name: r for r in resources}
    state.specs = {r.name: ResourceSpec.from_model(r) for r in resources}
    state.routes = list(routes)
    state.flows = {f.name: f for f in flows}
    state.schemas = {s.name: list(s.fields_ or []) for s in schemas}
    state.transformers = {}
    state.policies = {p.name: Policy(p.name, p.condition, p.description) for p in policies}
    state.buckets = {b.name: b for b in buckets}
    state.mail_templates = {t.name: t for t in templates}
    state.subscriptions = list(subscriptions)
    state.webhooks = list(webhooks)
    state.inbound_hooks = {h.slug: h for h in hooks}
    state.integrations = {i.key: i for i in integrations}
    state.schedules = list(schedules)
    state.code_files = {item.name: item for item in code_files}
    await attach_project(platform, state)
    for secret in secrets:
        try:
            state.secret_values[secret.name] = platform.box.open(secret.ciphertext, state.env_name)
        except Exception:  # sealed under another master key
            continue
    state.engine = PolicyEngine(state.policies, python=python_policies())
    # A broken schema is skipped and reported; the rest stay usable.
    state.schema_problems = []
    state.compiled_schemas = compile_schemas(state.schemas, problems=state.schema_problems)
    return state


_caches: weakref.WeakSet[EnvironmentCache] = weakref.WeakSet()


def recheck(*, announce: bool = True) -> None:
    """A definition changed: every loaded environment is checked against the database on its next use, in this process and (through
    the cluster) in every other server process."""
    for cache in _caches:
        cache._checked.clear()
    if announce:
        cluster.announce("envs.recheck")


@cluster.handles("envs.recheck")
def _recheck_here(payload: dict[str, Any]) -> None:
    recheck(announce=False)


@cluster.handles("envs.forget")
def _forget_here(payload: dict[str, Any]) -> None:
    for cache in list(_caches):
        cache.forget(payload.get("env"), announce=False)


class EnvironmentCache:
    """Loaded :class:`EnvironmentState` objects, by environment and version.

    Every request needs its environment's state, and checking that the loaded state is still current is a database read. Within
    ``env_state_ttl`` seconds of the last check the loaded state is served without asking again: a change made through this process
    drops it at once (``forget``), and one made by another process is seen when the interval ends.
    """

    def __init__(self, platform: Platform) -> None:
        self.platform = platform
        self._states: dict[str, EnvironmentState] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        #: Released versions: what each ``(environment, name)`` last resolved to (``(checked, row id, status)``), and the loaded states.
        self._versions: dict[tuple[str, str], tuple[float, str | None, str | None]] = {}
        self._version_states: dict[str, EnvironmentState] = {}
        #: When each environment's loaded version was last confirmed current.
        self._checked: dict[str, float] = {}
        _caches.add(self)

    @property
    def ttl(self) -> float:
        return float(getattr(self.platform.settings, "env_state_ttl", 0) or 0)

    async def get(self, env: str) -> EnvironmentState:
        cached = self._states.get(env)
        ttl = self.ttl
        if cached is not None and ttl > 0 and time.monotonic() - self._checked.get(env, 0.0) < ttl:
            return cached
        if cached is not None:
            versions = await Environment.filter(name=env).values_list("version", flat=True)
            version = versions[0] if versions else None
            if version is None:
                self.forget(env, announce=False)
                raise HTTPException(status_code=404, detail=f"no environment {env!r}")
            if cached.version == version:
                self._checked[env] = time.monotonic()
                return cached
        environment = await Environment.filter(name=env).first()
        if environment is None:
            raise HTTPException(status_code=404, detail=f"no environment {env!r}")
        lock = self._locks.setdefault(env, asyncio.Lock())
        async with lock:
            cached = self._states.get(env)
            if cached is not None and cached.version == environment.version:
                self._checked[env] = time.monotonic()
                return cached
            state = await load_state(self.platform, environment)
            self._states[env] = state
            self._checked[env] = time.monotonic()
            return state

    async def get_version(self, env: str, name: str) -> EnvironmentState:
        """The state that answers ``/rest/<name>``: the live definitions for ``v1``, else a released version's frozen ones."""
        if name == "v1":
            return await self.get(env)
        from pawabase_server.db.models import ReleasedVersion
        from pawabase_server.environments.versions import state_from_snapshot

        key = (env, name)
        known = self._versions.get(key)
        ttl = self.ttl
        if known is None or ttl <= 0 or time.monotonic() - known[0] >= ttl:
            row = await ReleasedVersion.filter(environment__name=env, name=name).first()
            known = (time.monotonic(), row.id if row else None, row.status if row else None)
            self._versions[key] = known
        _, row_id, status = known
        if row_id is None:
            raise HTTPException(status_code=404, detail=f"API version {name!r} does not exist")
        if status == "retired":
            raise HTTPException(status_code=410, detail=f"API version {name!r} has been retired")
        state = self._version_states.get(row_id)
        if state is None:
            row = await ReleasedVersion.get(id=row_id)
            environment = await Environment.filter(name=env).first()
            if environment is None:
                raise HTTPException(status_code=404, detail=f"no environment {env!r}")
            state = await state_from_snapshot(
                self.platform, environment, row.snapshot, name=name, scope=f"{name}-{row.id}"
            )
            self._version_states[row_id] = state
        return state

    def forget(self, env: str | None = None, *, announce: bool = True) -> None:
        """Drop what is loaded for *env* (every environment when ``None``), here and, unless *announce* is off, in every other server
        process, so the next request anywhere loads the definitions as they are now."""
        if announce:
            cluster.announce("envs.forget", {"env": env})
        if env is None:
            self._versions.clear()
            self._version_states.clear()
            self._states.clear()
            self._checked.clear()
            return
        self._states.pop(env, None)
        self._checked.pop(env, None)
        for key in [k for k in self._versions if k[0] == env]:
            row_id = self._versions.pop(key)[1]
            self._version_states.pop(row_id, None)


async def bump(environment_id: str) -> None:
    """Mark an environment's definitions as changed."""
    await Environment.filter(id=environment_id).update(version=F("version") + 1)
    recheck()
