"""The instance's data definitions, loaded once per version.

Every definition change counts up :class:`DefinitionVersion`. A request reads the current version (one indexed
query, at most once per ``state_ttl``) and reuses the loaded :class:`DataState`, including its compiled API, until it moves.
Several processes therefore agree without any invalidation messages. Policies are idhub's: the engine is asked for on every use.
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
    DefinitionVersion,
    Resource,
    SchemaDef,
    TransformerDef,
)
from tablo.engine.source import DataSource
from tablo.engine.store import ResourceSpec, ResourceStore
from tablo.platform.dburl import data_schema_name, with_schema
from tablo.platform.settings import InstanceSettings

if TYPE_CHECKING:
    from tablo.container import Tablo

SEALED_PREFIX = "enc:"
VERSION_ROW = 1


@dataclass
class DataState:
    """Everything defined about the instance's data, at one version."""

    platform: Tablo
    instance: InstanceSettings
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
        return self.instance.settings or {}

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
        """Where resource data lives: the project's own database (its binding), or the instance's, in one schema."""
        if self.project_database:
            return with_schema(self.project_database)
        if self.project_problem:
            raise HTTPException(status_code=503, detail=f"this project's database cannot be reached: {self.project_problem}")
        settings = self.platform.settings
        return with_schema(settings.data_url or settings.database_url)

    def database_source(self) -> str:
        """Where the data database comes from: ``project`` (its binding) or ``default``."""
        return "project" if self.project_database else "default"

    def data_schema(self) -> str:
        return data_schema_name()

    async def source(self) -> DataSource:
        return await self.platform.sources.get(self.platform.tuned(self.database_url()), alias="data")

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
        """The Sillo application serving the data plane."""
        if self._compiled is None:
            async with self._lock:
                if self._compiled is None:
                    # A true cycle: the compiler works on states.
                    from tablo.rest.build import compile_api

                    self._compiled = compile_api(self)
        return self._compiled


async def attach_database(tablo: Tablo, state: DataState) -> None:
    """Note where the project's own database is, if it has one. One that cannot be read is not an error here: the definitions load,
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


async def current_version() -> int:
    """The definition version. The row is made on first use, so every process watches the same one."""
    for _ in range(2):
        rows = await DefinitionVersion.filter(id=VERSION_ROW).values_list("version", flat=True)
        if rows:
            return rows[0]
        try:
            await DefinitionVersion.create(id=VERSION_ROW)
        except IntegrityError:  # another process made it first
            continue
    return 1


async def load_state(tablo: Tablo, instance: InstanceSettings, version: int) -> DataState:
    state = DataState(platform=tablo, instance=instance, version=version)
    state.define(
        await Resource.all(),
        {s.name: list(s.fields_ or []) for s in await SchemaDef.all()},
        {t.name: dict(t.definition or {}) for t in await TransformerDef.all()},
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


def resource_from(row: dict[str, Any]) -> Resource:
    """An unsaved resource from its definition, as the API reports one."""
    values = {name: row[name] for name in RESOURCE_FIELDS if row.get(name) is not None}
    values.setdefault("table", row["name"])
    values.setdefault("id_type", "ulid")
    return Resource(fields_=_fields_of(row), **values)


async def state_from_snapshot(tablo: Tablo, instance: InstanceSettings, snapshot: dict[str, Any], *, name: str | None = None, scope: str | None = None) -> DataState:
    """A state built from frozen definitions, without copying them into the live rows."""
    state = DataState(platform=tablo, instance=instance, version=await current_version(), version_name=name, cache_scope=scope)
    definitions = snapshot.get("definitions") or {}
    state.define(
        [resource_from(row) for row in definitions.get("resources") or []],
        {row["name"]: _fields_of(row) for row in definitions.get("schemas") or []},
        {row["name"]: dict(row.get("definition") or {}) for row in definitions.get("transformers") or []},
    )
    state.engine = PolicyEngine({row["name"]: policy_from_definition(row["name"], row) for row in definitions.get("policies") or []})
    await attach_database(tablo, state)
    return state


class StateCache:
    """The loaded :class:`DataState`, and released versions.

    Within ``state_ttl`` seconds of the last check the loaded state is served without asking the database: a change made through
    this process drops it at once (``forget``), and one made by another process is seen when the interval ends.
    """

    def __init__(self, tablo: Tablo) -> None:
        self.tablo = tablo
        self._state: DataState | None = None
        self._lock = asyncio.Lock()
        #: When the loaded version was last confirmed current.
        self._checked = 0.0
        #: Released versions: name -> ``(when asked, status, state)``.
        self._versions: dict[str, tuple[float, str | None, DataState | None]] = {}

    async def get(self) -> DataState:
        instance = await self.tablo.instance.get()
        state = self._state
        if state is None or time.monotonic() - self._checked >= self.tablo.settings.state_ttl:
            async with self._lock:
                version = await current_version()
                state = self._state
                if state is None or state.version != version:
                    state = self._state = await load_state(self.tablo, instance, version)
                self._checked = time.monotonic()
        state.instance = instance
        state.engine = await self.tablo.kit.engine()
        return state

    async def get_version(self, name: str) -> DataState:
        """The state that answers ``/rest/<name>``: the live definitions for ``v1``, else a released version's frozen ones (control's)."""
        if name == "v1":
            return await self.get()
        instance = await self.tablo.instance.get()
        held = self._versions.get(name)
        if held is None or time.monotonic() - held[0] >= self.tablo.settings.version_ttl:
            held = self._versions[name] = await self._ask(instance, name, held)
        _, status, state = held
        if status is None:
            raise HTTPException(status_code=404, detail=f"API version {name!r} does not exist")
        if status == "retired" or state is None:
            raise HTTPException(status_code=410, detail=f"API version {name!r} has been retired")
        state.instance = instance
        return state

    async def _ask(self, instance: InstanceSettings, name: str, held: tuple | None) -> tuple[float, str | None, DataState | None]:
        try:
            reply = await self.tablo.call("control", "GET", f"/internal/v1/versions/{name}")
            if reply.status_code == 404:
                return time.monotonic(), None, None
            reply.raise_for_status()
            body = reply.json()
        except (httpx.HTTPError, ValueError) as exc:
            if held is not None:
                return time.monotonic(), held[1], held[2]
            raise Unavailable(f"control: {exc}") from exc
        if body.get("status") == "retired":
            return time.monotonic(), "retired", None
        digest = hashlib.sha256(json.dumps(body.get("definitions"), sort_keys=True, default=str).encode()).hexdigest()
        state = await state_from_snapshot(self.tablo, instance, body, name=name, scope=f"{name}-{digest[:16]}")
        return time.monotonic(), "active", state

    async def bump(self) -> None:
        """The definitions changed: every process loads them again."""
        await current_version()
        await DefinitionVersion.filter(id=VERSION_ROW).update(version=F("version") + 1)
        self.forget()

    def forget(self) -> None:
        """Drop what this process loaded."""
        self._state = None
        self._checked = 0.0
        self._versions.clear()

    def forget_versions(self) -> None:
        self._versions.clear()
