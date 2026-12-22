"""An environment's secrets: ``/platform/v1/secrets`` to manage them, ``/env/v1/secrets/{name}/value`` for the services."""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime
from typing import Any

from gatekit import actor, manage, require_service
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, SilloApp, json, no_content
from sillo.exceptions import HTTPException

from control.container import control_of
from control.delivery.common import audit, changed
from control.delivery.secrets.models import Secret
from control.delivery.secrets.sealing import mask
from control.delivery.state import box_of, load
from control.platform.fields import upsert

SECRET_NAME = re.compile(r"^[A-Z][A-Z0-9_]{0,127}$")


class SecretPut(BaseModel):
    value: str = Field(min_length=1, max_length=65536)
    description: str = ""
    rotate_every_days: int | None = Field(default=None, ge=1, le=3650)


class SecretRotate(BaseModel):
    """Rotate to a value you give, or leave it empty to have Pawabase generate one."""

    value: str | None = Field(default=None, min_length=1, max_length=65536)


class SecretSettings(BaseModel):
    description: str | None = None
    #: ``0`` clears the schedule.
    rotate_every_days: int | None = Field(default=None, ge=0, le=3650)


def secret_status(secret: Secret) -> dict[str, Any]:
    """How old a secret's value is, and whether its rotation reminder has come due."""
    since = secret.rotated_at or secret.created_at
    age = (datetime.now(UTC) - since).days if since else None
    every = secret.rotate_every_days
    return {
        "version": secret.version,
        "rotated_at": secret.rotated_at.isoformat() if secret.rotated_at else None,
        "age_days": age,
        "rotate_every_days": every,
        "due": bool(every and age is not None and age >= every),
        "has_previous": bool(secret.previous_ciphertext),
    }


async def _secret(name: str) -> Secret:
    found = await Secret.get_or_none(name=name)
    if found is None:
        raise HTTPException(status_code=404, detail="no such secret")
    return found


def register(r: Router) -> None:
    base = "/secrets"

    @r.get(base, tags=["secrets"], summary="List secrets (values are never returned)")
    async def list_secrets(ctx: HttpContext):
        manage(ctx)
        state = await load(control_of(ctx))
        return {
            "data": [
                {
                    "name": s.name,
                    "description": s.description,
                    "preview": mask(state.secret_values.get(s.name)),
                    "updated_at": s.updated_at.isoformat() if s.updated_at else None,
                    "updated_by": s.updated_by,
                    **secret_status(s),
                }
                for s in await Secret.all()
            ]
        }

    @r.put(f"{base}/{{name}}", tags=["secrets"], request_model=SecretPut, summary="Set a secret")
    async def put_secret(ctx: HttpContext, name: str, payload: SecretPut):
        manage(ctx)
        if not SECRET_NAME.match(name):
            raise HTTPException(status_code=422, detail="secret names are UPPER_SNAKE_CASE")
        existing = await Secret.get_or_none(name=name)
        defaults: dict[str, Any] = {
            "ciphertext": box_of(control_of(ctx)).seal(payload.value),
            "description": payload.description,
            "updated_by": actor(ctx),
        }
        if existing is not None:
            defaults.update(previous_ciphertext=existing.ciphertext, version=existing.version + 1, rotated_at=datetime.now(UTC))
        if payload.rotate_every_days is not None:
            defaults["rotate_every_days"] = payload.rotate_every_days
        await upsert(Secret, name=name, defaults=defaults)
        await changed(ctx, "secret.set", name)
        return {"name": name, "reference": f"secret://{name}"}

    @r.patch(f"{base}/{{name}}", tags=["secrets"], request_model=SecretSettings, summary="Change a secret's description or rotation reminder")
    async def secret_settings(ctx: HttpContext, name: str, payload: SecretSettings):
        manage(ctx)
        found = await _secret(name)
        if payload.description is not None:
            found.description = payload.description
        if payload.rotate_every_days is not None:
            found.rotate_every_days = payload.rotate_every_days or None
        await found.save()
        await audit(ctx, "secret.updated", target=name)
        return {"name": name, **secret_status(found)}

    @r.post(f"{base}/{{name}}/rotate", tags=["secrets"], request_model=SecretRotate, summary="Replace a secret's value, keeping the old one for rollback")
    async def rotate_secret(ctx: HttpContext, name: str, payload: SecretRotate):
        manage(ctx)
        found = await _secret(name)
        generated = payload.value is None
        value = payload.value or secrets.token_urlsafe(32)
        found.previous_ciphertext = found.ciphertext
        found.ciphertext = box_of(control_of(ctx)).seal(value)
        found.version += 1
        found.rotated_at = datetime.now(UTC)
        found.updated_by = actor(ctx)
        await found.save()
        await changed(ctx, "secret.rotated", name, {"version": found.version})
        # A generated value is shown once, here; a value you supplied you already have.
        return {"name": name, "version": found.version, **({"value": value} if generated else {})}

    @r.post(f"{base}/{{name}}/rollback", tags=["secrets"], summary="Put back the value a rotation replaced")
    async def rollback_secret(ctx: HttpContext, name: str):
        manage(ctx)
        found = await Secret.get_or_none(name=name)
        if found is None or not found.previous_ciphertext:
            raise HTTPException(status_code=404, detail="there is no earlier value to go back to")
        found.ciphertext, found.previous_ciphertext = found.previous_ciphertext, found.ciphertext
        found.version += 1
        found.rotated_at = datetime.now(UTC)
        await found.save()
        await changed(ctx, "secret.rolled_back", name, {"version": found.version})
        return {"name": name, "version": found.version}

    @r.delete(f"{base}/{{name}}", tags=["secrets"], summary="Delete a secret")
    async def delete_secret(ctx: HttpContext, name: str):
        manage(ctx)
        if not await Secret.filter(name=name).delete():
            raise HTTPException(status_code=404, detail="no such secret")
        await changed(ctx, "secret.deleted", name)
        return no_content()


def mount(app: SilloApp) -> None:
    r = Router(prefix="/env/v1", tags=["internal"])

    @r.get("/secrets/{name}/value", summary="A secret's value, for the instance's services (secret key)")
    async def value(ctx: HttpContext, name: str):
        require_service(ctx)
        state = await load(control_of(ctx))
        if name not in state.secret_values:
            raise HTTPException(status_code=404, detail="no such secret")
        return json({"value": state.secret_values[name]}, headers={"cache-control": "no-store"})

    app.mount_router(r)
