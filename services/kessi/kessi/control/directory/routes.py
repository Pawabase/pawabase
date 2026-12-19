"""A person's API keys and devices, and the same for an administrator looking after an environment."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from kessi.container import kessi_of
from kessi.control.gate.deps import reach, signed_in_user
from kessi.credentials.machines import service as machines
from kessi.credentials.machines.models import Machine, MachineKey
from kessi.credentials.user_keys import service as user_keys
from kessi.credentials.user_keys.models import UserApiKey
from kessi.identity.accounts.service import get_user
from kessi.identity.devices import service as devices
from kessi.identity.devices.models import Device


class KeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=list, max_length=50)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    org: str | None = Field(default=None, max_length=63)


class MachineCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: str = Field(default="service", description="`service` or `agent`")
    description: str = Field(default="", max_length=500)
    roles: list[str] = Field(default_factory=list, max_length=50)
    permissions: list[str] = Field(default_factory=list, max_length=200)
    org: str | None = Field(default=None, max_length=63)
    app_metadata: dict[str, Any] = Field(default_factory=dict)


class MachineUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    roles: list[str] | None = Field(default=None, max_length=50)
    permissions: list[str] | None = Field(default=None, max_length=200)
    org: str | None = Field(default=None, max_length=63)
    app_metadata: dict[str, Any] | None = None
    disabled: bool | None = None


class MachineKeyCreate(BaseModel):
    name: str = Field(default="", max_length=120)
    scopes: list[str] = Field(default_factory=list, max_length=50)
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


def register(r: Router) -> None:
    @r.get("/user/api-keys", summary="Your API keys", tags=["api-keys"])
    async def my_keys(ctx: HttpContext):
        user, _ = await signed_in_user(ctx)
        rows = await UserApiKey.filter(user=user, revoked_at=None).order_by("-id")
        return {"data": [user_keys.view(row) for row in rows]}

    @r.post(
        "/user/api-keys", request_model=KeyCreate, summary="Create an API key", tags=["api-keys"]
    )
    async def make_key(ctx: HttpContext, payload: KeyCreate):
        user, principal = await signed_in_user(ctx)
        if str(principal.claims.get("sid", "")).startswith(user_keys.SESSION_PREFIX):
            raise HTTPException(status_code=403, detail="an API key cannot create API keys")
        config = await kessi_of(ctx).config(user.env)
        try:
            plaintext, row = await user_keys.create(
                config,
                user,
                name=payload.name.strip(),
                scopes=payload.scopes,
                expires_in_days=payload.expires_in_days,
                org=payload.org,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await kessi_of(ctx).emit(
            user.env,
            "user.api_key_created",
            {"user_id": str(user.id), "key_id": str(row.id)},
            actor=str(user.id),
        )
        return created({**user_keys.view(row), "key": plaintext})

    @r.delete("/user/api-keys/{key_id}", summary="Revoke an API key", tags=["api-keys"])
    async def revoke_key(ctx: HttpContext, key_id: str):
        user, _ = await signed_in_user(ctx)
        done = await UserApiKey.filter(id=key_id, user=user, revoked_at=None).update(
            revoked_at=datetime.now(UTC)
        )
        if not done:
            raise HTTPException(status_code=404, detail="no such API key")
        await kessi_of(ctx).emit(
            user.env,
            "user.api_key_revoked",
            {"user_id": str(user.id), "key_id": key_id},
            actor=str(user.id),
        )
        return no_content()

    @r.get("/user/devices", summary="Devices you have signed in from", tags=["devices"])
    async def my_devices(ctx: HttpContext):
        user, _ = await signed_in_user(ctx)
        current, _durable = devices.identify(ctx)
        rows = await Device.filter(user=user, revoked_at=None).order_by("-last_seen_at")
        return {"data": [devices.view(row, current=current) for row in rows]}

    @r.delete("/user/devices/{device_id}", summary="Forget a device", tags=["devices"])
    async def forget_device(ctx: HttpContext, device_id: str):
        user, _ = await signed_in_user(ctx)
        done = await Device.filter(id=device_id, user=user, revoked_at=None).update(
            revoked_at=datetime.now(UTC), trusted_until=None
        )
        if not done:
            raise HTTPException(status_code=404, detail="no such device")
        return no_content()


def register_admin(r: Router, *, prefix: str = "/envs/{env}", tag: str = "admin", internal: bool = True) -> None:
    """The directory's administration routes, for a secret key that reaches the environment (``/admin/v1`` and ``/platform/v1/.../auth``)."""
    base = prefix

    async def user_or_404(env: str, user_id: str):
        user = await get_user(env, user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="no such user")
        return user

    @r.get(f"{base}/api-keys", tags=[tag], summary="Every user API key")
    async def all_keys(ctx: HttpContext, env: str):
        await reach(ctx, env)
        limit = max(1, min(int(ctx.query_params.get("limit", 100)), 500))
        rows = (
            await UserApiKey.filter(env=env).prefetch_related("user").order_by("-id").limit(limit)
        )
        return {"data": [user_keys.view(row, email=row.user.email) for row in rows]}

    @r.delete(
        f"{base}/api-keys/{{key_id}}",
        tags=[tag],
        summary="Revoke a user's key",
    )
    async def revoke(ctx: HttpContext, env: str, key_id: str):
        await reach(ctx, env)
        done = await UserApiKey.filter(id=key_id, env=env, revoked_at=None).update(
            revoked_at=datetime.now(UTC)
        )
        if not done:
            raise HTTPException(status_code=404, detail="no such API key")
        return no_content()

    # ── machine identities ──────────────────────────────────────────────

    async def machine_or_404(env: str, machine_id: str) -> Machine:
        machine = await Machine.get_or_none(id=machine_id, env=env)
        if machine is None:
            raise HTTPException(status_code=404, detail="no such machine")
        return machine

    @r.get(f"{base}/machines", tags=[tag], summary="Machines (services and agents)")
    async def list_machines(ctx: HttpContext, env: str):
        await reach(ctx, env)
        rows = await Machine.filter(env=env).order_by("-id").limit(500)
        counts = {
            str(m.id): await MachineKey.filter(machine=m, revoked_at=None).count() for m in rows
        }
        return {"data": [machines.view(m, keys=counts[str(m.id)]) for m in rows]}

    @r.post(
        f"{base}/machines",
        tags=[tag],
        request_model=MachineCreate,
        summary="Create a machine",
    )
    async def create_machine(ctx: HttpContext, env: str, payload: MachineCreate):
        await reach(ctx, env)
        config = await kessi_of(ctx).config(env)
        try:
            machine = await machines.create(
                config,
                name=payload.name.strip(),
                kind=payload.kind,
                description=payload.description,
                roles=payload.roles,
                permissions=payload.permissions,
                org=payload.org,
                app_metadata=payload.app_metadata,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await kessi_of(ctx).emit(env, "machine.created", {"machine_id": str(machine.id)}, actor="admin")
        return created(machines.view(machine, keys=0))

    @r.get(f"{base}/machines/{{machine_id}}", tags=[tag], summary="One machine")
    async def get_machine(ctx: HttpContext, env: str, machine_id: str):
        await reach(ctx, env)
        machine = await machine_or_404(env, machine_id)
        keys = await MachineKey.filter(machine=machine).order_by("-id")
        return {
            **machines.view(machine, keys=sum(1 for k in keys if k.revoked_at is None)),
            "key_list": [machines.key_view(k) for k in keys],
        }

    @r.patch(
        f"{base}/machines/{{machine_id}}",
        tags=[tag],
        request_model=MachineUpdate,
        summary="Change a machine, or disable it",
    )
    async def update_machine(ctx: HttpContext, env: str, machine_id: str, payload: MachineUpdate):
        await reach(ctx, env)
        machine = await machine_or_404(env, machine_id)
        config = await kessi_of(ctx).config(env)
        given = payload.model_fields_set
        try:
            await machines.update(
                config,
                machine,
                name=payload.name.strip() if payload.name else None,
                description=payload.description,
                roles=payload.roles,
                permissions=payload.permissions,
                org=payload.org,
                clear_org="org" in given and payload.org is None,
                app_metadata=payload.app_metadata,
                disabled=payload.disabled,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await kessi_of(ctx).emit(env, "machine.updated", {"machine_id": machine_id}, actor="admin")
        return machines.view(machine)

    @r.delete(f"{base}/machines/{{machine_id}}", tags=[tag], summary="Delete a machine")
    async def delete_machine(ctx: HttpContext, env: str, machine_id: str):
        await reach(ctx, env)
        machine = await machine_or_404(env, machine_id)
        await MachineKey.filter(machine=machine).delete()
        await machine.delete()
        await kessi_of(ctx).emit(env, "machine.deleted", {"machine_id": machine_id}, actor="admin")
        return no_content()

    @r.post(
        f"{base}/machines/{{machine_id}}/keys",
        tags=[tag],
        request_model=MachineKeyCreate,
        summary="Create a key for a machine",
    )
    async def create_machine_key(
        ctx: HttpContext, env: str, machine_id: str, payload: MachineKeyCreate
    ):
        machine = await machine_or_404(env, machine_id)
        config = await kessi_of(ctx).config(env)
        try:
            plaintext, row = await machines.create_key(
                config,
                machine,
                name=payload.name.strip(),
                scopes=payload.scopes,
                expires_in_days=payload.expires_in_days,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await kessi_of(ctx).emit(
            env,
            "machine.key_created",
            {"machine_id": machine_id, "key_id": str(row.id)},
            actor="admin",
        )
        return created({**machines.key_view(row), "key": plaintext, "client_id": machine_id})

    @r.delete(
        f"{base}/machines/{{machine_id}}/keys/{{key_id}}",
        tags=[tag],
        summary="Revoke a machine's key",
    )
    async def revoke_machine_key(ctx: HttpContext, env: str, machine_id: str, key_id: str):
        await reach(ctx, env)
        machine = await machine_or_404(env, machine_id)
        done = await MachineKey.filter(id=key_id, machine=machine, revoked_at=None).update(
            revoked_at=datetime.now(UTC)
        )
        if not done:
            raise HTTPException(status_code=404, detail="no such key")
        await kessi_of(ctx).emit(
            env,
            "machine.key_revoked",
            {"machine_id": machine_id, "key_id": key_id},
            actor="admin",
        )
        return no_content()

    @r.get(
        f"{base}/users/{{user_id}}/api-keys",
        tags=[tag],
        summary="One user's API keys",
    )
    async def keys_of(ctx: HttpContext, env: str, user_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        rows = await UserApiKey.filter(user=user).order_by("-id")
        return {"data": [user_keys.view(row) for row in rows]}

    @r.get(
        f"{base}/users/{{user_id}}/devices",
        tags=[tag],
        summary="One user's devices",
    )
    async def devices_of(ctx: HttpContext, env: str, user_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        rows = await Device.filter(user=user, revoked_at=None).order_by("-last_seen_at")
        return {"data": [devices.view(row) for row in rows]}

    @r.delete(
        f"{base}/users/{{user_id}}/devices/{{device_id}}",
        tags=[tag],
        summary="Forget one of a user's devices",
    )
    async def forget(ctx: HttpContext, env: str, user_id: str, device_id: str):
        await reach(ctx, env)
        user = await user_or_404(env, user_id)
        done = await Device.filter(id=device_id, user=user, revoked_at=None).update(
            revoked_at=datetime.now(UTC), trusted_until=None
        )
        if not done:
            raise HTTPException(status_code=404, detail="no such device")
        return no_content()

    @r.get(f"{base}/devices", tags=[tag], summary="Recent devices")
    async def recent_devices(ctx: HttpContext, env: str):
        await reach(ctx, env)
        limit = max(1, min(int(ctx.query_params.get("limit", 100)), 500))
        rows = (
            await Device.filter(env=env, revoked_at=None)
            .prefetch_related("user")
            .order_by("-last_seen_at")
            .limit(limit)
        )
        return {
            "data": [
                {**devices.view(row), "user_email": row.user.email, "user_id": str(row.user_id)}
                for row in rows
            ]
        }
