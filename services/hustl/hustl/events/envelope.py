"""One platform event as hustl's consumers see it (the old ``core/events.PlatformEvent``), read from the instance's CloudEvents."""

from __future__ import annotations

import fnmatch
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from hustl.platform.ids import new_ulid


@dataclass(slots=True)
class PlatformEvent:
    """One thing that happened: ``name`` (``order.paid``), where (``env``), its ``payload``, who published it and who caused it."""

    name: str
    env: str
    payload: Any = None
    source: str = "unknown"
    actor: str | None = None
    id: str = field(default_factory=new_ulid)
    occurred_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    request_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlatformEvent:
        """From the old envelope, or from a CloudEvent of the stream ``pawabase:events``."""
        if "type" in data and "name" not in data:
            data = {
                "name": data["type"], "env": data.get("env"), "payload": data.get("data"), "source": data.get("source") or "unknown",
                "actor": data.get("actor"), "id": data.get("id"), "occurred_at": data.get("time"), "request_id": data.get("request_id"),
            }
        known = {name for name in cls.__dataclass_fields__}
        return cls(**{key: value for key, value in data.items() if key in known and value is not None})

    def matches(self, pattern: str) -> bool:
        return fnmatch.fnmatchcase(self.name, pattern)
