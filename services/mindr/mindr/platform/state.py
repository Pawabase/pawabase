"""What mindr knows of an environment it doesn't own the definitions of: tables from tablo, flows from hustl, secrets from nesto, limits
from kessi's registry. Each is read when first needed and held for the one request or run, so a change elsewhere shows on the next."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from vetto.engine import PolicyEngine

from mindr.platform.schemas import compile_schemas
from mindr.platform.services import ServiceError, segment

if TYPE_CHECKING:
    from mindr.container import Mindr

ENVIRONMENTS = "pawabase:environments"
#: Marks the tables that hold a knowledge base on a server that still keeps them as tables.
KNOWLEDGE_TAG = "knowledge"


class Registry:
    """Environments' settings, from the copy kessi keeps in Redis, else from kessi itself. Held a few seconds."""

    TTL = 5.0

    def __init__(self, platform: Mindr) -> None:
        self.platform = platform
        self._held: dict[str, tuple[float, dict[str, Any]]] = {}

    def forget(self, env: str) -> None:
        self._held.pop(env, None)

    async def settings(self, env: str) -> dict[str, Any]:
        held = self._held.get(env)
        if held is not None and held[0] > time.monotonic():
            return held[1]
        raw = await self.platform.redis.hget(ENVIRONMENTS, env) if self.platform.redis is not None else None
        if raw:
            row = json.loads(raw)
        else:
            try:
                row = await self.platform.services.request("GET", f"/platform/v1/envs/{segment(env)}", env=env)
            except ServiceError:
                row = {}
        settings = (row.get("settings") if isinstance(row, dict) else None) or {}
        self._held[env] = (time.monotonic() + self.TTL, settings)
        return settings


class TableSpec:
    """A table's fields as the old data layer saw them: its columns, the key and the timestamps included."""

    def __init__(self, row: dict[str, Any]) -> None:
        self.name = row["name"]
        self.primary_key = row.get("primary_key") or "id"
        self.id_type = row.get("id_type") or "ulid"
        self.fields: list[dict[str, Any]] = list(row.get("fields") or [])
        self.relations: list[dict[str, Any]] = list(row.get("relations") or [])
        self.owner_field = row.get("owner_field")
        self.field_map = {f["name"]: f for f in self.fields}
        self.field_map.setdefault(self.primary_key, {"name": self.primary_key, "type": self.id_type if self.id_type in ("uuid", "ulid") else "integer"})
        if row.get("timestamps", True):
            for name in ("created_at", "updated_at"):
                self.field_map.setdefault(name, {"name": name, "type": "datetime"})
        if self.owner_field:
            self.field_map.setdefault(self.owner_field, {"name": self.owner_field, "type": "string"})


@dataclass
class Tables:
    resources: dict[str, Any] = field(default_factory=dict)
    specs: dict[str, TableSpec] = field(default_factory=dict)
    schemas: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    compiled_schemas: dict[str, Any] = field(default_factory=dict)


class EnvState:
    def __init__(self, platform: Mindr, env: str, engine: PolicyEngine) -> None:
        self.platform = platform
        self.env_name = env
        self.engine = engine
        #: The secrets connections named, by name. Filled by :meth:`unlock`.
        self.secret_values: dict[str, str] = {}
        self._tables: Tables | None = None
        self._flows: dict[str, Any] | None = None

    async def _definitions(self, kind: str) -> list[dict[str, Any]]:
        try:
            answer = await self.platform.services.request("GET", f"/platform/v1/envs/{segment(self.env_name)}/{kind}", env=self.env_name)
        except ServiceError:
            return []
        return answer["data"] if isinstance(answer, dict) else []

    async def tables(self) -> Tables:
        if self._tables is None:
            if self.platform.data is not None:
                rows = [r for r in await self.platform.data.resources(self.env_name) if KNOWLEDGE_TAG not in (r.get("tags") or [])]
                schemas = await self.platform.data.schemas(self.env_name)
            else:
                rows = [r for r in await self._definitions("resources") if KNOWLEDGE_TAG not in (r.get("tags") or [])]
                schemas = {s["name"]: s.get("fields") or [] for s in await self._definitions("schemas")}
            blank = {"description": "", "operations": {}, "owner_field": None}
            self._tables = Tables(
                resources={r["name"]: SimpleNamespace(**(blank | r)) for r in rows},
                specs={r["name"]: TableSpec(r) for r in rows},
                schemas=schemas,
                compiled_schemas=compile_schemas(schemas),
            )
        return self._tables

    async def flows(self) -> dict[str, Any]:
        if self._flows is None:
            self._flows = {r["name"]: SimpleNamespace(name=r["name"], description=r.get("description") or "") for r in await self._definitions("flows")}
        return self._flows

    async def secret_names(self) -> set[str]:
        return {row["name"] for row in await self._definitions("secrets")}

    async def unlock(self, *connections: Any) -> None:
        """Fetch the secrets *connections* name. One that isn't set is left out, and using it says so."""
        for name in {c.secret for c in connections if c.secret} - set(self.secret_values):
            try:
                found = await self.platform.services.request("GET", f"/env/v1/secrets/{segment(name)}/value", env=self.env_name)
            except ServiceError as error:
                if error.status != 404:
                    raise
                continue
            self.secret_values[name] = found["value"]

    async def project_limits(self) -> dict[str, Any]:
        """The plan's limits. Empty means the installation has none."""
        return (await self.platform.registry.settings(self.env_name)).get("project_limits") or {}

    @property
    def environment(self) -> Any:
        """The old state's environment row: tests and copied code still read ``.id`` and ``.name``."""
        return SimpleNamespace(id=self.env_name, name=self.env_name)
