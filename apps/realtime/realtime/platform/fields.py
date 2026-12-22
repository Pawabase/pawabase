"""Field types and record helpers every realtime model shares."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from sillo.record import Model
from tortoise import fields
from tortoise.exceptions import FieldError, IntegrityError

from realtime.platform.ids import new_ulid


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


async def upsert(model: Any, defaults: Mapping[str, Any] | None = None, **lookup: Any) -> tuple[Any, bool]:
    """Update the row matching *lookup* with *defaults*, or create it. A concurrent insert is retried as an update."""
    values = dict(defaults or {})

    async def update() -> Any | None:
        instance = await model.filter(**lookup).first()
        if instance is None:
            return None
        for name, value in values.items():
            setattr(instance, name, value)
        await instance.save()
        return instance

    instance = await update()
    if instance is not None:
        return instance, False
    try:
        return await model.create(**lookup, **values), True
    except IntegrityError:
        instance = await update()
        if instance is None:
            raise
        return instance, False
