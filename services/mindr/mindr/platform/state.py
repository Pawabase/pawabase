"""What mindr knows of the instance it doesn't own the definitions of: tables from tablo, flows from hustl, secrets from nesto, limits
from kessi's settings. Each is read when first needed and held for the one request or run, so a change elsewhere shows on the next."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from vetto.engine import PolicyEngine

from mindr.platform.schemas import compile_schemas
from mindr.platform.services import ServiceError, segment

if TYPE_CHECKING:
    from mindr.container import Mindr

#: Marks the tables that hold a knowledge base on a server that still keeps them as tables.
KNOWLEDGE_TAG = "knowledge"


class Registry:
    """The project's settings, from kessi. Held a few seconds."""

    TTL = 5.0

    def __init__(self, platform: Mindr) -> None:
        self.platform = platform
        self._held: tuple[float, dict[str, Any]] | None = None

    def forget(self) -> None:
        self._held = None

    async def settings(self) -> dict[str, Any]:
        held = self._held
        if held is not None and held[0] > time.monotonic():
            return held[1]
        try:
            row = await self.platform.services.request("GET", "/platform/v1/settings")
        except ServiceError:
            row = {}
        settings = (row.get("settings") if isinstance(row, dict) else None) or {}
        self._held = (time.monotonic() + self.TTL, settings)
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


class State:
    def __init__(self, platform: Mindr, engine: PolicyEngine) -> None:
        self.platform = platform
        self.engine = engine
        #: The secrets connections named, by name. Filled by :meth:`unlock`.
        self.secret_values: dict[str, str] = {}
        self._tables: Tables | None = None
        self._flows: dict[str, Any] | None = None

    async def _definitions(self, kind: str) -> list[dict[str, Any]]:
        owner = {"resources": "/rest/v1/manage", "schemas": "/rest/v1/manage", "flows": "/flows/v1/manage", "secrets": "/mail/v1/manage"}[kind]
        try:
            answer = await self.platform.services.request("GET", f"{owner}/{kind}")
        except ServiceError:
            return []
        return answer["data"] if isinstance(answer, dict) else []

    async def tables(self) -> Tables:
        if self._tables is None:
            if self.platform.data is not None:
                rows = [r for r in await self.platform.data.resources() if KNOWLEDGE_TAG not in (r.get("tags") or [])]
                schemas = await self.platform.data.schemas()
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
                found = await self.platform.services.request("GET", f"/env/v1/secrets/{segment(name)}/value")
            except ServiceError as error:
                if error.status != 404:
                    raise
                continue
            self.secret_values[name] = found["value"]

    async def project_limits(self) -> dict[str, Any]:
        """The plan's limits. Empty means the installation has none."""
        return (await self.platform.registry.settings()).get("project_limits") or {}
