"""One environment's definitions, as the documentation reads them."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any


@dataclass
class Spec:
    name: str
    fields: list[dict[str, Any]]
    primary_key: str = "id"
    id_type: str = "ulid"
    timestamps: bool = True
    relations: list[dict[str, Any]] = field(default_factory=list)

    @property
    def field_map(self) -> dict[str, dict[str, Any]]:
        return {f["name"]: f for f in self.fields if f.get("name")}

    def writable(self) -> set[str]:
        skip = {self.primary_key, "created_at", "updated_at", "deleted_at"}
        return {name for name, item in self.field_map.items() if name not in skip and not item.get("read_only")}


@dataclass
class EnvDocs:
    settings: dict[str, Any]
    project_name: str
    resources: dict[str, Any]
    specs: dict[str, Spec]
    flows: dict[str, Any]
    routes: list[Any]
    environment: Any


def of_rows(*, project_ref: str = "", settings: dict[str, Any], project_name: str, resources: list[dict[str, Any]], flows: list[dict[str, Any]], routes: list[dict[str, Any]]) -> EnvDocs:
    held = {row["name"]: SimpleNamespace(**{**row, "description": row.get("description") or ""}) for row in resources if row.get("name")}
    specs = {
        name: Spec(
            name=name,
            fields=list(row.get("fields") or []),
            primary_key=row.get("primary_key") or "id",
            id_type=row.get("id_type") or "ulid",
            timestamps=row.get("timestamps", True),
            relations=list(row.get("relations") or []),
        )
        for name, row in ((r["name"], r) for r in resources if r.get("name"))
    }
    flow_map = {
        row["name"]: SimpleNamespace(name=row["name"], description=row.get("description") or "", definition=row.get("definition") or {})
        for row in flows
        if row.get("name")
    }
    route_rows = [
        SimpleNamespace(
            method=row.get("method") or "GET",
            path=row.get("path") or "/",
            handler=row.get("handler") or "",
            handler_type=row.get("handler_type") or "flow",
            policy=row.get("policy"),
            description=row.get("description") or "",
            rate_limit=row.get("rate_limit"),
            cache_ttl=row.get("cache_ttl"),
            input_fields=row.get("input_fields") or [],
        )
        for row in routes
    ]
    environment = SimpleNamespace(name=project_ref, slug=project_ref, project_id="")
    return EnvDocs(settings, project_name, held, specs, flow_map, route_rows, environment)
