"""``/platform/v1/envs``: the registry of environments and each one's auth settings.

nesto manages the rest of an environment (definitions, secrets, versions) and calls these routes for the registry and the ``auth`` section.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from kessi.container import kessi_of
from kessi.control.directory import rules as directory_rules
from kessi.control.environments import service as environments
from kessi.control.environments.config import AuthConfig
from kessi.control.environments.models import Environment
from kessi.control.gate.context import require_service
from kessi.credentials.api_keys import service as api_keys
from kessi.identity.accounts import legal, signup_form
from kessi.identity.emails import branding
from kessi.security.captcha import service as captcha


class EnvCreate(BaseModel):
    name: str = Field(min_length=1, max_length=63)
    project_name: str = Field(default="", max_length=200)
    auth: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] = Field(default_factory=dict)
    #: Also make the project's default keys when it has none yet (the first environment).
    default_keys: bool = True


class EnvUpdate(BaseModel):
    project_name: str | None = Field(default=None, max_length=200)
    is_default: bool | None = None
    settings: dict[str, Any] | None = None
    #: Merged into the auth section; a key set to null is removed.
    auth: dict[str, Any] | None = None


def clean_auth(auth: dict[str, Any]) -> dict[str, Any]:
    """The auth settings that may be stored, each section validated by its owner. Raises 422 listing what is wrong."""
    unknown = sorted(set(auth) - AuthConfig.WRITABLE)
    if unknown:
        raise HTTPException(status_code=422, detail=f"{', '.join(unknown)} {'is not an auth setting' if len(unknown) == 1 else 'are not auth settings'}")
    cleaners = {
        "directory": directory_rules.clean,
        "signup_form": signup_form.clean,
        "legal": legal.clean,
        "branding": branding.clean_branding,
        "captcha": captcha.clean,
    }
    out = dict(auth)
    try:
        for name, cleaner in cleaners.items():
            if out.get(name) is not None:
                out[name] = cleaner(out[name], strict=True)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return out


async def _environment(ctx: HttpContext, env: str) -> Environment:
    context = require_service(ctx)
    environment = await Environment.get_or_none(name=env)
    if environment is None:
        raise HTTPException(status_code=404, detail=f"environment {env!r} does not exist")
    if not context.reaches(env) and context.key_id != "admin":
        raise HTTPException(status_code=403, detail="this key does not reach that environment")
    return environment


def register_platform(r: Router) -> None:
    @r.get("/envs", tags=["environments"], summary="List environments")
    async def list_envs(ctx: HttpContext):
        context = require_service(ctx)
        rows = await Environment.all()
        return {"data": [environments.view(e) for e in rows if context.key_id == "admin" or context.reaches(e.name)]}

    @r.post("/envs", tags=["environments"], request_model=EnvCreate, summary="Create an environment")
    async def create_env(ctx: HttpContext, payload: EnvCreate):
        k = kessi_of(ctx)
        require_service(ctx)
        environment = await environments.create(k, payload.name, project_name=payload.project_name, auth=clean_auth(payload.auth), settings=payload.settings)
        made = await api_keys.ensure_default_keys(k, created_by="platform") if payload.default_keys else {}
        return created({**environments.view(environment), "keys": made})

    @r.get("/envs/{env}", tags=["environments"], summary="One environment, with its auth settings")
    async def get_env(ctx: HttpContext, env: str):
        environment = await _environment(ctx, env)
        return {**environments.view(environment), "auth": environment.auth or {}}

    @r.patch("/envs/{env}", tags=["environments"], request_model=EnvUpdate, summary="Change an environment or its auth settings")
    async def update_env(ctx: HttpContext, env: str, payload: EnvUpdate):
        k = kessi_of(ctx)
        environment = await _environment(ctx, env)
        if payload.project_name is not None:
            environment.project_name = payload.project_name
        if payload.settings is not None:
            environment.settings = payload.settings
        if payload.auth is not None:
            merged = {**(environment.auth or {}), **payload.auth}
            environment.auth = clean_auth({key: value for key, value in merged.items() if value is not None})
        await environment.save()
        if payload.is_default:
            await environments.make_default(k, environment)
        k.configs.forget(env)
        await environments.publish(k)
        await k.emit(env, "environment.updated", {"environment": env, "auth": payload.auth is not None})
        return {**environments.view(environment), "auth": environment.auth or {}}

    @r.delete("/envs/{env}", tags=["environments"], summary="Delete an environment (?confirm=<name>)")
    async def delete_env(ctx: HttpContext, env: str):
        environment = await _environment(ctx, env)
        if ctx.query_params.get("confirm") != env:
            raise HTTPException(status_code=400, detail=f"add ?confirm={env} to delete this environment and everyone in it")
        await environments.delete(kessi_of(ctx), environment)
        return {"deleted": env}
