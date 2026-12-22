"""Managing named policies (``/platform/v1/policies``), and reading them for the other services' gates (``/access/v1``).

Conditions are written in ``gatekit.policy.engine``'s language, the old server's. Services evaluate them; idhub only keeps them and announces a
change by raising ``pawabase:policy_version``.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from gatekit.policy.engine import PolicyError, validate_condition

from idhub.access.policies.models import PolicyDef
from idhub.container import idhub_of
from idhub.control.gate.context import require_service
from idhub.control.gate.deps import reach


class PolicyBody(BaseModel):
    name: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,62}$")
    description: str = ""
    condition: Any


def view(row: PolicyDef) -> dict[str, Any]:
    return {
        "id": row.id,
        "name": row.name,
        "description": row.description,
        "condition": row.condition,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "updated_at": row.updated_at.isoformat() if row.updated_at else None,
    }


def checked(body: PolicyBody) -> dict[str, Any]:
    try:
        validate_condition(body.condition)
    except PolicyError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return body.model_dump()


async def _changed(ctx: HttpContext, action: str, name: str) -> None:
    k = idhub_of(ctx)
    await k.events.bump_policy_version()
    await k.emit(f"policies.{action}", {"name": name})


async def _lookup(name: str) -> PolicyDef:
    row = await PolicyDef.get_or_none(name=name)
    if row is None:
        raise HTTPException(status_code=404, detail=f"no policy {name!r}")
    return row


def register_platform(r: Router) -> None:
    @r.get("/policies", tags=["policies"], summary="List policies")
    async def list_policies(ctx: HttpContext):
        await reach(ctx)
        return {"data": [view(row) for row in await PolicyDef.all()]}

    @r.post("/policies", tags=["policies"], request_model=PolicyBody, summary="Create policy")
    async def create_policy(ctx: HttpContext, payload: PolicyBody):
        await reach(ctx)
        data = checked(payload)
        if await PolicyDef.filter(name=payload.name).exists():
            raise HTTPException(status_code=409, detail="policy already exists")
        row = await PolicyDef.create(**data)
        await _changed(ctx, "created", row.name)
        return created(view(row))

    @r.get("/policies/{key}", tags=["policies"], summary="Get policy")
    async def get_policy(ctx: HttpContext, key: str):
        await reach(ctx)
        return view(await _lookup(key))

    @r.put("/policies/{key}", tags=["policies"], request_model=PolicyBody, summary="Replace policy")
    async def replace_policy(ctx: HttpContext, key: str, payload: PolicyBody):
        await reach(ctx)
        row = await _lookup(key)
        for field, value in checked(payload).items():
            setattr(row, field, value)
        await row.save()
        await _changed(ctx, "updated", key)
        return view(row)

    @r.delete("/policies/{key}", tags=["policies"], summary="Delete policy")
    async def delete_policy(ctx: HttpContext, key: str):
        await reach(ctx)
        await (await _lookup(key)).delete()
        await _changed(ctx, "deleted", key)
        return no_content()


def register_access(r: Router) -> None:
    @r.get("/policies", summary="The named policies, for another service's gate", exclude_from_schema=True)
    async def for_services(ctx: HttpContext):
        require_service(ctx)
        return {"data": [{"name": p.name, "description": p.description, "condition": p.condition} for p in await PolicyDef.all()]}
