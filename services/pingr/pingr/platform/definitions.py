"""What pingr needs to know about an environment's resources, as tablo's ``GET /platform/v1/envs/{env}/resources`` describes them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

TIMESTAMP_FIELDS = ("created_at", "updated_at")


@dataclass
class Resource:
    """One resource's definition: what its rows hold, who may read them, and whether its changes are broadcast."""

    name: str
    realtime: bool = False
    primary_key: str = "id"
    id_type: str = "integer"
    timestamps: bool = True
    owner_field: str | None = None
    fields: list[dict[str, Any]] = field(default_factory=list)
    operations: dict[str, Any] = field(default_factory=dict)
    relations: list[dict[str, Any]] = field(default_factory=list)
    #: Every column by name, the implicit ones (key, timestamps, owner) included.
    field_map: dict[str, dict[str, Any]] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.field_map = {spec["name"]: spec for spec in self.fields}
        self.field_map.setdefault(self.primary_key, {"name": self.primary_key, "type": self.id_type if self.id_type in ("uuid", "ulid") else "integer"})
        if self.timestamps:
            for name in TIMESTAMP_FIELDS:
                self.field_map.setdefault(name, {"name": name, "type": "datetime"})
        if self.owner_field:
            self.field_map.setdefault(self.owner_field, {"name": self.owner_field, "type": "string"})

    @classmethod
    def from_definition(cls, data: Mapping[str, Any]) -> Resource:
        return cls(
            name=data["name"],
            realtime=bool(data.get("realtime")),
            primary_key=data.get("primary_key") or "id",
            id_type=data.get("id_type") or "integer",
            timestamps=bool(data.get("timestamps", True)),
            owner_field=data.get("owner_field"),
            fields=list(data.get("fields") or []),
            operations=dict(data.get("operations") or {}),
            relations=list(data.get("relations") or []),
        )

    def operation(self, name: str) -> dict[str, Any] | None:
        """An operation's settings, or ``None`` when it is off."""
        settings = self.operations.get(name)
        return settings if settings and settings.get("enabled") else None

    @property
    def readable(self) -> dict[str, Any] | None:
        """The settings of the operation that lets a caller read one row: ``get``, else ``list``."""
        return self.operation("get") or self.operation("list")

    @property
    def refers_to_schemas(self) -> bool:
        def refers(spec: Mapping[str, Any]) -> bool:
            if not spec:
                return False
            return spec.get("type") == "ref" or any(refers(f) for f in spec.get("fields") or []) or refers(spec.get("items") or {})

        return any(refers(spec) for spec in self.fields)


@dataclass
class Definitions:
    """An environment's resources by name, and the shared schemas their ``ref`` fields name."""

    resources: dict[str, Resource] = field(default_factory=dict)
    schemas: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
