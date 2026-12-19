"""Field types and record helpers every tendo model shares."""

from __future__ import annotations

from typing import Any

from sillo.record import Model
from tortoise import fields
from tortoise.exceptions import FieldError

from tendo.platform.ids import new_ulid


def ulid_pk() -> fields.CharField:
    """A ULID primary key, generated when the row is created."""
    return fields.CharField(max_length=26, primary_key=True, default=new_ulid)


class AnyJSONField(fields.JSONField):
    """A JSON column that also stores bare strings (Tortoise treats a ``str`` as already-encoded JSON)."""

    def to_db_value(self, value: Any, instance: Any) -> Any:
        if isinstance(value, str):
            return self.encoder(value)
        return super().to_db_value(value, instance)

    def to_python_value(self, value: Any) -> Any:
        try:
            return super().to_python_value(value)
        except FieldError:
            return value


class Stamped(Model):
    """A table keyed by ULID. Sillo's ``Model`` adds ``created_at``, ``updated_at`` and ``deleted_at``."""

    id = ulid_pk()

    class Meta:
        abstract = True


def dump(instance: Any) -> dict[str, Any]:
    """A row as JSON-ready data, without soft-delete bookkeeping: what the API shows of it."""
    data = {name: getattr(instance, name, None) for name in instance._meta.fields_db_projection}
    data.pop("deleted_at", None)
    return {key: value.isoformat() if hasattr(value, "isoformat") else value for key, value in data.items()}
