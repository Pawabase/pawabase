"""``/platform/v1``: the project's API keys, and ``/internal/v1/keys/resolve`` for the other services' gates."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from kessi.container import kessi_of
from kessi.control.environments.models import Environment
from kessi.control.gate.context import require_service
from kessi.control.gate.deps import reach
from kessi.credentials.api_keys import scopes as key_scopes
from kessi.credentials.api_keys import service as api_keys
from kessi.credentials.api_keys.models import ApiKey
from kessi.credentials.machines import service as machines
from kessi.credentials.user_keys import service as user_keys
from kessi.platform.ids import utcnow


class KeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    role: Literal["publishable", "secret"] = "publishable"
    #: The environments it reaches: omitted, the one in the path; ``"all"``, every one; or a list of names.
    environments: list[str] | Literal["all"] | None = None
    scopes: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None
    allowed_ips: list[str] = Field(default_factory=list)
    allowed_routes: list[str] = Field(default_factory=list)


class KeyRotate(BaseModel):
    grace_hours: int = Field(default=24, ge=0, le=24 * 30)


class Exchange(BaseModel):
    token: str = Field(min_length=20, max_length=120)
    env: str
    ip: str | None = None


class Resolve(BaseModel):
    key: str = Field(min_length=8, max_length=200)
    env: str | None = None


def _actor(ctx: HttpContext) -> str:
    context = require_service(ctx)
    return f"key:{context.key_id}" if context.key_id else "admin"


async def _environment(ctx: HttpContext, env: str) -> Environment:
    context = require_service(ctx)
    environment = await Environment.get_or_none(name=env)
    if environment is None:
        raise HTTPException(status_code=404, detail=f"environment {env!r} does not exist")
    if not context.reaches(env):
        raise HTTPException(status_code=403, detail="this key does not reach that environment")
    return environment


def _reached(key: ApiKey, every: list[str]) -> list[str]:
    return list(key.environments) if key.environments else every


async def _key(environment: Environment, key_id: str) -> ApiKey:
    try:
        key = await ApiKey.get_or_none(id=key_id)
    except ValueError:
        key = None
    if key is None or (key.environments and environment.name not in key.environments):
        raise HTTPException(status_code=404, detail="no such key")
    return key


def register_platform(r: Router) -> None:
    @r.get("/key-scopes", tags=["keys"], summary="Every scope an API key can hold")
    async def scope_catalog(ctx: HttpContext):
        require_service(ctx)
        return key_scopes.catalog()

    @r.get("/envs/{env}/keys", tags=["keys"], summary="List API keys")
    async def list_keys(ctx: HttpContext, env: str):
        """The keys that reach this environment, or with ``?scope=project`` every key of the project."""
        environment = await _environment(ctx, env)
        rows = await ApiKey.all().order_by("-created_at")
        if ctx.query_params.get("scope") != "project":
            rows = [key for key in rows if not key.environments or environment.name in key.environments]
        return {"data": [api_keys.view(key) for key in rows]}

    @r.post("/envs/{env}/keys", tags=["keys"], request_model=KeyCreate, summary="Create an API key (shown once)")
    async def create_key(ctx: HttpContext, env: str, payload: KeyCreate):
        k = kessi_of(ctx)
        environment = await _environment(ctx, env)
        caller = require_service(ctx)
        try:
            wanted_scopes = key_scopes.validate(payload.scopes, role=payload.role)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if not key_scopes.covers(caller.scopes, wanted_scopes):
            raise HTTPException(status_code=403, detail="a key can only create keys with scopes it holds itself")
        every = [e.name for e in await Environment.all()]
        names = [environment.name] if payload.environments is None else [] if payload.environments == "all" else payload.environments
        reached = names or every
        if caller.key_id != "admin" and not all(caller.reaches(n) for n in reached):
            raise HTTPException(status_code=403, detail="a key can only create keys for environments it reaches itself")
        full, key = await api_keys.create_key(
            k,
            payload.name,
            payload.role,
            environments_=names,
            scopes=wanted_scopes,
            expires_at=payload.expires_at,
            allowed_ips=payload.allowed_ips,
            allowed_routes=payload.allowed_routes,
            created_by=_actor(ctx),
        )
        await k.emit(env, "key.created", {"key_id": str(key.id), "role": payload.role, "scopes": wanted_scopes, "environments": names or ["*"]})
        return created({**api_keys.view(key), "key": full})

    @r.post("/envs/{env}/keys/{key_id}/rotate", tags=["keys"], request_model=KeyRotate, summary="Issue a replacement key; the old one works for a grace period")
    async def rotate_key(ctx: HttpContext, env: str, key_id: str, payload: KeyRotate):
        k = kessi_of(ctx)
        environment = await _environment(ctx, env)
        old = await _key(environment, key_id)
        if old.revoked_at is not None:
            raise HTTPException(status_code=404, detail="no such active key")
        caller = require_service(ctx)
        every = [e.name for e in await Environment.all()]
        if caller.key_id != "admin" and not all(caller.reaches(n) for n in _reached(old, every)):
            raise HTTPException(status_code=403, detail="this key reaches environments yours does not")
        full, new = await api_keys.create_key(
            k,
            old.name,
            old.role,
            environments_=list(old.environments or []),
            scopes=list(old.scopes or []),
            allowed_ips=list(old.allowed_ips or []),
            allowed_routes=list(old.allowed_routes or []),
            created_by=_actor(ctx),
        )
        ends = utcnow() + timedelta(hours=payload.grace_hours)
        old.expires_at = ends if old.expires_at is None else min(old.expires_at, ends)
        if payload.grace_hours == 0:
            old.revoked_at = utcnow()
            await k.events.revoke_key(str(old.id))
        await old.save(update_fields=["expires_at", "revoked_at"])
        await k.emit(env, "key.rotated", {"key_id": str(old.id), "new_key": str(new.id), "grace_hours": payload.grace_hours})
        return created({**api_keys.view(new), "key": full, "replaces": str(old.id), "old_key_ends": ends.isoformat()})

    @r.post("/envs/{env}/keys/{key_id}/revoke", tags=["keys"], summary="Revoke an API key")
    async def revoke_key(ctx: HttpContext, env: str, key_id: str):
        k = kessi_of(ctx)
        environment = await _environment(ctx, env)
        key = await _key(environment, key_id)
        caller = require_service(ctx)
        every = [e.name for e in await Environment.all()]
        if caller.key_id != "admin" and not all(caller.reaches(n) for n in _reached(key, every)):
            raise HTTPException(status_code=403, detail="this key reaches environments yours does not")
        await api_keys.revoke(k, key)
        return api_keys.view(key)


def register_internal(r: Router) -> None:
    @r.post("/keys/resolve", request_model=Resolve, summary="What an API key allows, for another service's gate", exclude_from_schema=True)
    async def resolve(ctx: HttpContext, payload: Resolve):
        require_service(ctx)
        try:
            return await api_keys.resolve(kessi_of(ctx), payload.key, payload.env)
        except api_keys.KeyRejected as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    @r.post("/tokens/exchange", request_model=Exchange, summary="The access token a personal (pbu_) or machine (pbm_) key stands for", exclude_from_schema=True)
    async def exchange(ctx: HttpContext, payload: Exchange):
        config = await reach(ctx, payload.env)
        k = kessi_of(ctx)
        mint = user_keys.mint if user_keys.looks_like_key(payload.token) else machines.mint
        try:
            return {"access_token": await mint(k, payload.token, env=payload.env, config=config, ip=payload.ip), "expires_in": user_keys.TOKEN_TTL}
        except (user_keys.KeyRefused, machines.MachineRefused) as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
