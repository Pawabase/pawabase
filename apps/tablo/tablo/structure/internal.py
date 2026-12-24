"""``/internal/v1/schema/*``: planning and applying tables for definitions control holds (import, released versions)."""

from __future__ import annotations

from typing import Any

from gatekit.data import NeedsPostgres
from pydantic import BaseModel, Field, ValidationError
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from tablo.capture import cdc
from tablo.container import Tablo
from tablo.database.engine import refuse_vectors
from tablo.definitions.bodies import ResourceBody
from tablo.definitions.fields import SchemaError as FieldError
from tablo.definitions.fields import validate_fields
from tablo.definitions.state import resource_from
from tablo.engine.sql import SqlError
from tablo.engine.store import ResourceSpec
from tablo.platform.http import SERVICE
from tablo.platform.ids import new_ulid
from tablo.structure import schema


class PlanBody(BaseModel):
    resources: list[dict[str, Any]] = Field(default_factory=list)


class ApplyBody(BaseModel):
    resource: dict[str, Any]
    #: Change ids from the plan. Omitted: every change that only adds.
    changes: list[str] | None = None
    origin: str = Field(default="api", max_length=24)
    actor: str | None = None


def spec_of(row: dict[str, Any]) -> ResourceSpec:
    """The table a definition describes. Raises ``ValueError`` saying what is wrong with it."""
    name = row.get("name") or "a resource without a name"
    fields = row.get("fields", row.get("fields_")) or []
    try:
        ResourceBody.model_validate({key: row[key] for key in ("name", "table", "primary_key", "id_type", "indexes") if row.get(key) is not None} | {"fields": fields})
        validate_fields(fields)
        return ResourceSpec.from_model(resource_from(row))
    except ValidationError as exc:
        first = exc.errors()[0]
        raise ValueError(f"resource {name}: {'.'.join(str(part) for part in first['loc'])}: {first['msg']}") from exc
    except (FieldError, SqlError) as exc:
        raise ValueError(f"resource {name}: {exc}") from exc


def register(r: Router, tablo: Tablo) -> None:
    @r.post("/schema/plan", auth=SERVICE, tags=["internal"], request_model=PlanBody, summary="What the tables need for these definitions")
    async def plan(ctx: HttpContext, payload: PlanBody):
        source = await (await tablo.state()).source()
        data, problems = [], []
        for row in payload.resources:
            try:
                spec = spec_of(row)
                refuse_vectors(source.dialect, spec.fields)
                seen = await schema.observe(source, spec)
                changes = schema.plan(source.dialect, spec, seen, new_ulid(), detect_renames=False)
            except (ValueError, schema.SchemaError, NeedsPostgres) as exc:
                problems.append(str(exc))
                continue
            data.append({"resource": spec.name, "changes": [change.view() for change in changes]})
        return {"data": data, "problems": problems}

    @r.post("/schema/apply", auth=SERVICE, tags=["internal"], request_model=ApplyBody, summary="Apply a definition's chosen changes to its table")
    async def apply(ctx: HttpContext, payload: ApplyBody):
        source = await (await tablo.state()).source()
        try:
            spec = spec_of(payload.resource)
            refuse_vectors(source.dialect, spec.fields)
            migration = await schema.apply(
                source, spec, select=payload.changes, allow_destructive=payload.changes is not None,
                actor=payload.actor, origin=payload.origin,
            )  # fmt: skip
        except (ValueError, schema.SchemaError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await cdc.apply(tablo)
        return {"migration": {"id": migration.id, "number": migration.number} if migration else None}
