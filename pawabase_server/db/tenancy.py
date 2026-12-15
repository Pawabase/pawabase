"""Each project's platform data in its own database.

A project's environments, definitions, application users, keys and activity live in a ``pawabase`` schema inside the project's own
database, next to its application tables, once it has a :class:`ProjectPlatform` row that is ``ready``. A project without one keeps them
in the installation's database (``pawabase_core``), as every project did before, so an installation with no project databases runs as it
always has.

How queries find the right database: every model is read and written through the ORM's ``default`` connection. While a request (or a
job) works for a project with its own platform, ``default`` points at that project's database for the task (:func:`use_project`), and
the registry models below go to ``core``, the installation's database, through :class:`Router`. Outside a project, ``default`` *is* the
installation's database and the router stays out of the way.

The registry is what the installation must know without opening any project: which projects exist, where each one's database is, and
which project an environment name or an API key belongs to (:class:`EnvironmentIndex`, :class:`KeyIndex`, kept current by signals).
A project's database also holds a copy of its own ``pb_projects`` row, so joins from its environments and keys to their project work there.
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

from tortoise import connections
from tortoise.backends.base.config_generator import expand_db_url
from tortoise.exceptions import ConfigurationError
from tortoise.signals import post_delete, post_save

from pawabase_server.core.crypto import SecretBox
from pawabase_server.data.source import pinned_ca, tls_options
from pawabase_server.db.models import (
    ApiKey,
    Environment,
    EnvironmentIndex,
    KeyIndex,
    Project,
    ProjectDatabaseBinding,
    ProjectPlatform,
)
from pawabase_server.projects import refs

logger = logging.getLogger("pawabase.tenancy")

CORE = "core"
#: Models that always live in the installation's database: the registry, and what is shared by every process of the installation.
REGISTRY_MODELS = frozenset({
    "Project", "ProjectDatabaseBinding", "ProjectPlatform", "EnvironmentIndex", "KeyIndex", "AgentOperation", "UsageCounter",
    "AgentKey", "DatabaseConnector", "DatabaseBackup", "DatabaseBackupLog", "GatewayInstance", "WorkerHeartbeat", "Lease",
})
#: How long a project's answer (its client, or that it has none) is kept before the registry is asked again.
REGISTRY_TTL = 30.0
#: Connections each project's platform pool may hold: many projects share one process, and a managed database caps connections.
PROJECT_POOL_MAX = 4

_project: contextvars.ContextVar[str | None] = contextvars.ContextVar("pawabase_project", default=None)
_clients: dict[str, Any] = {}
_none_until: dict[str, float] = {}
_locks: dict[str, asyncio.Lock] = {}
_env_projects: dict[str, tuple[float, str | None]] = {}
_box: SecretBox | None = None


def configure(master_key: str) -> None:
    """The installation's key, to open a project's sealed database address. Called once at startup."""
    global _box
    _box = SecretBox(master_key)


def current_project() -> str | None:
    """The project whose platform database this task is using, if any."""
    return _project.get()


class Router:
    """Sends the registry models to ``core`` while a task uses a project's database; otherwise lets every model use ``default``."""

    def db_for_read(self, model: Any) -> str | None:
        if _project.get() is not None and model.__name__ in REGISTRY_MODELS:
            return CORE
        return None

    def db_for_write(self, model: Any) -> str | None:
        return self.db_for_read(model)


# ── a project's database client ─────────────────────────────────────────

def _place(url: str) -> tuple[str, int, str] | None:
    """Where a Postgres URL points: ``(host, port, database)``, or None for anything else (SQLite, an empty or odd address)."""
    parts = urlsplit(url or "")
    if not parts.scheme.startswith(("postgres", "asyncpg", "psycopg")) or not parts.hostname:
        return None
    return (parts.hostname.lower(), parts.port or 5432, parts.path.lstrip("/").split("?")[0])


def same_database(first: str, second: str) -> bool:
    """Whether two Postgres URLs name the same database (same host, port and database name, whatever role or options they carry)."""
    a, b = _place(first), _place(second)
    return a is not None and a == b


def _search_path(schema: str) -> Any:
    """Each new connection sets its own search path: a managed database's proxy (Pxxl's) does not pass on the one asked for when
    connecting, so the platform's tables would otherwise be read and made in ``public``. ``public`` stays second, for extensions."""
    quoted = schema.replace('"', "")

    async def init(connection: Any) -> None:
        await connection.execute(f'SET search_path TO "{quoted}", public')

    return init


def _reset(schema: str) -> Any:
    """What a connection runs when it goes back to the pool. asyncpg's own reset ends with ``RESET ALL``, which would put the search path
    back to ``public`` after the first use: the same clean-up, then the platform's schema again, in the one round trip it already costs."""
    quoted = schema.replace('"', "")

    async def reset(connection: Any) -> None:
        await connection.execute(
            f'SELECT pg_advisory_unlock_all(); CLOSE ALL; UNLISTEN *; RESET ALL; SET search_path TO "{quoted}", public'
        )

    return reset


def project_client(url: str, schema: str, *, name: str) -> Any:
    """A client for *schema* inside the database at *url*: TLS as the URL asks (a pinned certificate included), its own small pool."""
    url = url.replace("{env}", schema)  # a SQLite binding is a file per environment: the platform gets one of its own beside them
    plain, pinned = pinned_ca(url)
    plain, tls = tls_options(plain, pinned)
    info = expand_db_url(plain)
    credentials = dict(info["credentials"])
    credentials.update(tls)
    if info["engine"].endswith((".asyncpg", ".psycopg", ".postgres")):
        credentials.update({"schema": schema, "minsize": 0, "maxsize": PROJECT_POOL_MAX, "max_inactive_connection_lifetime": 300,
})
    module = __import__(info["engine"], fromlist=["client_class"])
    client_class = module.get_client_class(info) if hasattr(module, "get_client_class") else module.client_class
    client = client_class(connection_name=name, **credentials)
    if info["engine"].endswith((".asyncpg", ".psycopg", ".postgres")):
        # Tortoise passes only the pool options it knows: the search path is set by wrapping how it makes its pool.
        make_pool = client.create_pool

        async def create_pool(**kwargs: Any) -> Any:
            return await make_pool(**kwargs, init=_search_path(schema), reset=_reset(schema))

        client.create_pool = create_pool
    return client


async def _address(project_id: str) -> str | None:
    binding = await ProjectDatabaseBinding.get_or_none(project_id=project_id)
    if binding is None or _box is None:
        return None
    return refs.resolve_ref(_box, binding.connection_ref)


async def client_for(project_id: str) -> Any | None:
    """The client for the project's platform database, or ``None`` when its platform is in the installation's database."""
    client = _clients.get(project_id)
    if client is not None:
        return client
    if _none_until.get(project_id, 0.0) > time.monotonic():
        return None
    lock = _locks.setdefault(project_id, asyncio.Lock())
    async with lock:
        if project_id in _clients:
            return _clients[project_id]
        try:
            platform = await ProjectPlatform.get_or_none(project_id=project_id, status="ready")
        except ConfigurationError:  # no database configured here (a service without the platform's models)
            return None
        url = await _address(project_id) if platform is not None else None
        if platform is None or url is None:
            _none_until[project_id] = time.monotonic() + REGISTRY_TTL
            return None
        client = project_client(url, platform.schema, name=f"project:{project_id}")
        _clients[project_id] = client
        return client


async def forget(project_id: str) -> None:
    """Drop what is known of the project's platform (its client is closed): after it moved, or its database changed."""
    _none_until.pop(project_id, None)
    for name in [n for n, (_, pid) in _env_projects.items() if pid == project_id]:
        _env_projects.pop(name, None)
    client = _clients.pop(project_id, None)
    if client is not None:
        try:
            await client.close()
        except Exception:  # noqa: BLE001 - a pool that cannot close cleanly is dropped anyway
            logger.warning("closing the platform pool of %s failed", project_id)


async def close_all() -> None:
    for project_id in list(_clients):
        await forget(project_id)


@asynccontextmanager
async def use_project(project_id: str | None) -> AsyncIterator[bool]:
    """Within the block, platform models read and write the project's own database (when it has one). Yields whether it switched.

    Nested use of the same project is a no-op; a different project inside another one switches for the inner block only."""
    if not project_id or _project.get() == project_id:
        yield _project.get() is not None
        return
    client = await client_for(project_id)
    if client is None:
        if _project.get() is None:
            yield False
            return
        # inside another project's database: back to the installation's for this one
        client = connections.get(CORE)
    project_token = _project.set(project_id if client is not connections.get(CORE) else None)
    connection_token = connections.set("default", client)
    try:
        yield True
    finally:
        connections.reset(connection_token)
        _project.reset(project_token)


def enter(project_id: str, client: Any) -> tuple[Any, Any]:
    """Switch this task to *client* for *project_id* until :func:`leave` (for an ASGI layer that cannot use a ``with`` block)."""
    return _project.set(project_id), connections.set("default", client)


def leave(tokens: tuple[Any, Any]) -> None:
    project_token, connection_token = tokens
    connections.reset(connection_token)
    _project.reset(project_token)


# ── finding a project from what a request carries ──────────────────────

async def project_of_env(name: str) -> str | None:
    """The project an environment belongs to: by its full name (the registry's index), or by how a keyless address names it,
    ``<project id>.<environment>`` or the project id alone (the API reference page, file URLs). Cached for :data:`REGISTRY_TTL`."""
    cached = _env_projects.get(name)
    if cached is not None and cached[0] > time.monotonic():
        return cached[1]
    try:
        async with use_core():
            row = await EnvironmentIndex.get_or_none(name=name)
            project_id = row.project_id if row else None
            if project_id is None:
                candidate = name.rpartition(".")[0] if "." in name else name
                if candidate and await Project.filter(id=candidate).exists():
                    project_id = candidate
    except ConfigurationError:
        return None
    _env_projects[name] = (time.monotonic() + REGISTRY_TTL, project_id)
    return project_id


async def project_of_key(key_hash: str) -> str | None:
    try:
        async with use_core():
            row = await KeyIndex.get_or_none(key_hash=key_hash)
    except ConfigurationError:
        return None
    return row.project_id if row else None


@asynccontextmanager
async def use_env(name: str | None) -> AsyncIterator[bool]:
    """:func:`use_project` for the project the environment *name* belongs to."""
    project_id = await project_of_env(name) if name else None
    async with use_project(project_id) as switched:
        yield switched


@asynccontextmanager
async def use_core() -> AsyncIterator[None]:
    """Within the block, every model uses the installation's database (for work across projects, or the registry itself)."""
    if _project.get() is None:
        yield
        return
    project_token = _project.set(None)
    connection_token = connections.set("default", connections.get(CORE))
    try:
        yield
    finally:
        connections.reset(connection_token)
        _project.reset(project_token)


async def projects_with_platform() -> list[str]:
    """Every project whose platform is in its own database: background work visits each of these, and the installation's database."""
    async with use_core():
        return list(await ProjectPlatform.filter(status="ready").values_list("project_id", flat=True))


async def for_each_platform(work: Any) -> list[Any]:
    """Run ``await work()`` once against the installation's database and once inside each project that has its own platform.

    One project's failure (its database unreachable, say) is logged and does not stop the others."""
    results = []
    async with use_core():
        results.append(await work())
    for project_id in await projects_with_platform():
        try:
            async with use_project(project_id):
                results.append(await work())
        except Exception as error:  # noqa: BLE001
            logger.warning("background work for project %s failed: %s", project_id, error)
    return results


# ── keeping the registry current ───────────────────────────────────────

async def _upsert(model: Any, key: str, value: str, project_id: str) -> None:
    """Insert or update one index row (in the installation's database)."""
    updated = await model.filter(**{key: value}).update(project_id=project_id)
    if not updated:
        try:
            await model.create(**{key: value, "project_id": project_id})
        except Exception:  # noqa: BLE001 - written by another process meanwhile: it holds the same answer
            await model.filter(**{key: value}).update(project_id=project_id)


@post_save(Environment)
async def _environment_saved(sender: Any, instance: Environment, created: bool, using_db: Any, update_fields: Any) -> None:
    if not instance.project_id:  # not attached to a project yet: indexed once it is
        return
    async with use_core():
        await _upsert(EnvironmentIndex, "name", instance.name, instance.project_id)
    _env_projects.pop(instance.name, None)


@post_delete(Environment)
async def _environment_deleted(sender: Any, instance: Environment, using_db: Any) -> None:
    async with use_core():
        await EnvironmentIndex.filter(name=instance.name).delete()
    _env_projects.pop(instance.name, None)


@post_save(ApiKey)
async def _key_saved(sender: Any, instance: ApiKey, created: bool, using_db: Any, update_fields: Any) -> None:
    if (update_fields and "key_hash" not in update_fields) or not instance.project_id:
        return
    async with use_core():
        await _upsert(KeyIndex, "key_hash", instance.key_hash, instance.project_id)


@post_delete(ApiKey)
async def _key_deleted(sender: Any, instance: ApiKey, using_db: Any) -> None:
    async with use_core():
        await KeyIndex.filter(key_hash=instance.key_hash).delete()


@post_save(Project)
async def _project_saved(sender: Any, instance: Project, created: bool, using_db: Any, update_fields: Any) -> None:
    """Keep the project's own row current in its platform database (joins there read it)."""
    if _project.get() is not None:
        return  # written through the router to core already; the copy is refreshed below only from outside a project
    client = await client_for(instance.id)
    if client is None:
        return
    await mirror_project(instance, client)


async def mirror_project(project: Project, client: Any) -> None:
    values = {field: getattr(project, field) for field in project._meta.db_fields if field != "id"}
    exists = await Project.filter(id=project.id).using_db(client).exists()
    if exists:
        await Project.filter(id=project.id).using_db(client).update(**values)
    else:
        await Project.create(id=project.id, using_db=client, **values)


# ── backfilling the indexes (an installation that had none) ─────────────

async def rebuild_indexes() -> dict[str, int]:
    """Fill :class:`EnvironmentIndex` and :class:`KeyIndex` from the installation's database and every project platform."""
    envs = keys = 0

    async def collect() -> None:
        nonlocal envs, keys
        rows = await Environment.all().values("name", "project_id")
        key_rows = await ApiKey.all().values("key_hash", "project_id")
        async with use_core():
            for row in rows:
                if row["project_id"]:
                    await _upsert(EnvironmentIndex, "name", row["name"], row["project_id"])
            for row in key_rows:
                if row["project_id"]:
                    await _upsert(KeyIndex, "key_hash", row["key_hash"], row["project_id"])
        envs += len(rows)
        keys += len(key_rows)

    await for_each_platform(collect)
    _env_projects.clear()
    return {"environments": envs, "keys": keys}


# ── requests ────────────────────────────────────────────────────────────

import re  # noqa: E402 - kept with the request layer that uses it

#: Paths that name an environment: the platform API, realtime, signed file links, inbound hooks, docs, Studio's objects and sign-in pages.
ENV_IN_PATH = re.compile(
    r"/(?:envs|realtime|signed|links|files|callback|authorize|saml|token-keys|status|hooks/v1|docs/v1|dashboards/v1"
    r"|studio/api/(?:object|document|avatar))/([A-Za-z0-9_.-]+)"
)


def env_of_scope(scope: dict[str, Any]) -> str | None:
    """The environment a request names: in its path, its ``x-environment`` header or its ``environment`` query."""
    found = ENV_IN_PATH.search(scope.get("path", ""))
    if found:
        return found.group(1)
    for name, value in scope.get("headers") or ():
        if name == b"x-environment" and value:
            return value.decode("latin-1")
    query = (scope.get("query_string") or b"").decode("latin-1")
    for pair in query.split("&"):
        key, _, value = pair.partition("=")
        if key == "environment" and value:
            return value
    return None


class ProjectLayer:
    """An ASGI layer that runs a request in the platform database of the project whose environment it names (``db.tenancy``).

    Requests carrying only an API key are switched by the edge once it knows the key's project."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket") or _project.get() is not None:
            await self.app(scope, receive, send)
            return
        name = env_of_scope(scope)
        if not name:
            await self.app(scope, receive, send)
            return
        async with use_env(name):
            await self.app(scope, receive, send)


# ── transactions ────────────────────────────────────────────────────────

def _default_transaction_connection() -> None:
    """``in_transaction()`` with no name means ``default`` here: the installation has a second connection (``core``) only for the
    registry, and Tortoise would otherwise refuse every unnamed transaction once two connections are configured."""
    import tortoise.transactions as transactions

    original = transactions._get_connection
    if getattr(original, "pawabase_default", False):
        return

    def get_connection(connection_name: str | None) -> Any:
        return original(connection_name or "default")

    get_connection.pawabase_default = True  # type: ignore[attr-defined]
    transactions._get_connection = get_connection


_default_transaction_connection()
