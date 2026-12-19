"""An environment's data definitions, loaded once per version.

Every definition change counts up the environment's :class:`EnvironmentVersion`. A request reads the current version (one indexed
query, at most once per ``env_state_ttl``) and reuses the loaded :class:`EnvironmentState`, including its compiled API, until it moves.
Several processes therefore agree without any invalidation messages. Policies are kessi's: the engine is asked for on every use.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Any

import httpx
from gatekit import Unavailable
from sillo.exceptions import HTTPException
from tortoise.exceptions import IntegrityError
from tortoise.expressions import F
from vetto.engine import PolicyEngine, policy_from_definition

from tablo.connectors import address as connectors
from tablo.connectors.models import DatabaseBinding
from tablo.definitions.fields import compile_schemas
from tablo.definitions.models import (
    EnvironmentVersion,
    Resource,
    SchemaDef,
    TransformerDef,
)
from tablo.engine.source import DataSource
from tablo.engine.store import ResourceSpec, ResourceStore
from tablo.platform.dburl import data_schema_name, override, with_schema
from tablo.platform.registry import Environment

if TYPE_CHECKING:
    from tablo.container import Tablo

SEALED_PREFIX = "enc:"


@dataclass
class EnvironmentState:
    """Everything defined about one environment's data, at one version."""

    platform: Tablo
    environment: Environment
    env_name: str
    version: int
    #: Set on a state served as ``/rest/<name>`` from a released version, else ``None`` (the live definitions).
    version_name: str | None = None
    #: Keeps a released version's cached values apart from the live ones.
    cache_scope: str | None = None
    resources: dict[str, Resource] = field(default_factory=dict)
    specs: dict[str, ResourceSpec] = field(default_factory=dict)
    schemas: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    transformers: dict[str, dict[str, Any]] = field(default_factory=dict)
    engine: PolicyEngine = field(default_factory=PolicyEngine)
    #: The database the project uses instead of the instance's own, or why it cannot be reached.
    project_database: str | None = None
    project_problem: str | None = None
    compiled_schemas: dict[str, Any] = field(default_factory=dict)
    schema_problems: list[str] = field(default_factory=list)
    _compiled: Any = None
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def settings(self) -> dict[str, Any]:
        return self.environment.settings or {}

    def define(self, resources: list[Resource], schemas: dict[str, Any], transformers: dict[str, Any]) -> None:
        self.resources = {r.name: r for r in resources}
        self.specs = {r.name: ResourceSpec.from_model(r) for r in resources}
        self.schemas = schemas
        self.transformers = transformers
        # A broken schema is skipped and reported; the rest stay usable.
        self.schema_problems = []
        self.compiled_schemas = compile_schemas(schemas, problems=self.schema_problems)

    # ── data ─────────────────────────────────────────────────────────────

    def database_url(self) -> str:
        """Where this environment's resource data lives: ``<ENV>_DATA_URL`` from the process environment, the project's own database
        (its binding), or the instance's, one schema per environment."""
        own = override(self.env_name, "DATA_URL")
        if own:
            return own.replace("{env}", self.env_name)
        if self.project_database:
            return with_schema(self.project_database, self.env_name)
        if self.project_problem:
            raise HTTPException(status_code=503, detail=f"this project's database cannot be reached: {self.project_problem}")
        settings = self.platform.settings
        return with_schema(settings.data_url or settings.database_url, self.env_name)

    def database_source(self) -> str:
        """Where the data database comes from: ``environment`` (a variable), ``project`` (its binding) or ``default``."""
        if override(self.env_name, "DATA_URL"):
            return "environment"
        return "project" if self.project_database else "default"

    def data_schema(self) -> str:
        return data_schema_name(self.env_name)

    async def source(self) -> DataSource:
        return await self.platform.sources.get(self.platform.tuned(self.database_url()), alias=self.env_name)

    def spec(self, name: str) -> ResourceSpec:
        spec = self.specs.get(name)
        if spec is None:
            raise HTTPException(status_code=404, detail=f"no resource {name!r}")
        return spec

    async def store(self, name: str) -> ResourceStore:
        spec = self.spec(name)
        return ResourceStore(await self.source(), replace(spec))

    # ── compiled API ─────────────────────────────────────────────────────

    async def compiled(self) -> Any:
        """The Sillo application serving this environment's data plane."""
        if self._compiled is None:
            async with self._lock:
                if self._compiled is None:
                    # A true cycle: the compiler works on states.
                    from tablo.rest.build import compile_environment

                    self._compiled = compile_environment(self)
        return self._compiled


async def attach_database(tablo: Tablo, state: EnvironmentState) -> None:
    """Note where the project's own database is, if it has one. One that cannot be read is not an error here: the environment loads,
    and only a request that needs the data says why it cannot have it. Nothing is guessed in its place."""
    binding = await DatabaseBinding.first()
    if binding is None:
        return
    connector_id = connectors.connector_id_of(binding.connection_ref)
    if connector_id:
        state.project_database, state.project_problem = await connectors.address(tablo.box, connector_id)
        return
    try:
        state.project_database = tablo.box.open(binding.connection_ref.removeprefix(SEALED_PREFIX))
    except ValueError as exc:
        state.project_problem = str(exc)


async def current_version(env: str) -> int:
    """The environment's definition version. The row is made on first use, so every process watches the same one."""
    for _ in range(2):
        rows = await EnvironmentVersion.filter(env=env).values_list("version", flat=True)
        if rows:
            return rows[0]
        try:
            await EnvironmentVersion.create(env=env)
        except IntegrityError:  # another process made it first
            continue
    return 1


async def load_state(tablo: Tablo, environment: Environment, version: int) -> EnvironmentState:
    env = environment.name
    state = EnvironmentState(platform=tablo, environment=environment, env_name=env, version=version)
    state.define(
        await Resource.filter(env=env).all(),
        {s.name: list(s.fields_ or []) for s in await SchemaDef.filter(env=env).all()},
        {t.name: dict(t.definition or {}) for t in await TransformerDef.filter(env=env).all()},
    )
    await attach_database(tablo, state)
    return state


#: What a definition row may carry into a model made from a snapshot.
RESOURCE_FIELDS = (
    "name", "description", "table", "primary_key", "id_type", "operations", "relations", "transformer", "cache_ttl",
    "rate_limit", "events", "realtime", "capture", "timestamps", "owner_field", "indexes", "tags",
)  # fmt: skip


def _fields_of(row: dict[str, Any]) -> list[dict[str, Any]]:
    return list(row.get("fields", row.get("fields_")) or [])


def resource_from(env: str, row: dict[str, Any]) -> Resource:
    """An unsaved resource from its definition, as the API reports one."""
    values = {name: row[name] for name in RESOURCE_FIELDS if row.get(name) is not None}
    values.setdefault("table", row["name"])
    values.setdefault("id_type", "ulid")
    return Resource(env=env, fields_=_fields_of(row), **values)


async def state_from_snapshot(tablo: Tablo, environment: Environment, snapshot: dict[str, Any], *, name: str | None = None, scope: str | None = None) -> EnvironmentState:
    """A state built from frozen definitions, without copying them into the live rows."""
    env = environment.name
    state = EnvironmentState(platform=tablo, environment=environment, env_name=env, version=await current_version(env), version_name=name, cache_scope=scope)
    definitions = snapshot.get("definitions") or {}
    state.define(
        [resource_from(env, row) for row in definitions.get("resources") or []],
        {row["name"]: _fields_of(row) for row in definitions.get("schemas") or []},
        {row["name"]: dict(row.get("definition") or {}) for row in definitions.get("transformers") or []},
    )
    state.engine = PolicyEngine({row["name"]: policy_from_definition(row["name"], row) for row in definitions.get("policies") or []})
    await attach_database(tablo, state)
    return state


class EnvironmentCache:
    """Loaded :class:`EnvironmentState` objects, by environment and version.

    Within ``env_state_ttl`` seconds of the last check the loaded state is served without asking the database: a change made through
    this process drops it at once (``forget``), and one made by another process is seen when the interval ends.
    """

    def __init__(self, tablo: Tablo) -> None:
        self.tablo = tablo
        self._states: dict[str, EnvironmentState] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        #: When each environment's loaded version was last confirmed current.
        self._checked: dict[str, float] = {}
        #: Released versions: ``(environment, name)`` -> ``(when asked, status, state)``.
        self._versions: dict[tuple[str, str], tuple[float, str | None, EnvironmentState | None]] = {}

    async def get(self, env: str) -> EnvironmentState:
        environment = await self.tablo.registry.get(env)
        state = self._states.get(env)
        if state is None or time.monotonic() - self._checked.get(env, 0.0) >= self.tablo.settings.env_state_ttl:
            async with self._locks.setdefault(env, asyncio.Lock()):
                version = await current_version(env)
                state = self._states.get(env)
                if state is None or state.version != version:
                    state = self._states[env] = await load_state(self.tablo, environment, version)
                self._checked[env] = time.monotonic()
        state.environment = environment
        state.engine = await self.tablo.kit.engine(env)
        return state

    async def get_version(self, env: str, name: str) -> EnvironmentState:
        """The state that answers ``/rest/<name>``: the live definitions for ``v1``, else a released version's frozen ones (nesto's)."""
        if name == "v1":
            return await self.get(env)
        environment = await self.tablo.registry.get(env)
        key = (env, name)
        held = self._versions.get(key)
        if held is None or time.monotonic() - held[0] >= self.tablo.settings.version_ttl:
            held = self._versions[key] = await self._ask(environment, name, held)
        _, status, state = held
        if status is None:
            raise HTTPException(status_code=404, detail=f"API version {name!r} does not exist")
        if status == "retired" or state is None:
            raise HTTPException(status_code=410, detail=f"API version {name!r} has been retired")
        state.environment = environment
        return state

    async def _ask(self, environment: Environment, name: str, held: tuple | None) -> tuple[float, str | None, EnvironmentState | None]:
        env = environment.name
        try:
            reply = await self.tablo.call("nesto", "GET", f"/internal/v1/versions/{name}", env=env, params={"env": env})
            if reply.status_code == 404:
                return time.monotonic(), None, None
            reply.raise_for_status()
            body = reply.json()
        except (httpx.HTTPError, ValueError) as exc:
            if held is not None:
                return time.monotonic(), held[1], held[2]
            raise Unavailable(f"nesto: {exc}") from exc
        if body.get("status") == "retired":
            return time.monotonic(), "retired", None
        digest = hashlib.sha256(json.dumps(body.get("definitions"), sort_keys=True, default=str).encode()).hexdigest()
        state = await state_from_snapshot(self.tablo, environment, body, name=name, scope=f"{name}-{digest[:16]}")
        return time.monotonic(), "active", state

    async def bump(self, env: str) -> None:
        """The environment's definitions changed: every process loads them again."""
        await current_version(env)
        await EnvironmentVersion.filter(env=env).update(version=F("version") + 1)
        self.forget(env)

    async def bump_all(self) -> None:
        await EnvironmentVersion.all().update(version=F("version") + 1)
        self.forget()

    def forget(self, env: str | None = None) -> None:
        """Drop what this process loaded for *env* (every environment when ``None``)."""
        if env is None:
            self._states.clear()
            self._checked.clear()
            self._versions.clear()
            return
        self._states.pop(env, None)
        self._checked.pop(env, None)
        self.forget_versions(env)

    def forget_versions(self, env: str) -> None:
        for key in [key for key in self._versions if key[0] == env]:
            del self._versions[key]
