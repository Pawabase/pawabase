"""The registry of environments: creating, renaming the default, and choosing which one a request means.

Other services learn the registry from Redis (``pawabase:environments``, one JSON entry per name), which kessi rewrites on every change.
"""

from __future__ import annotations

import json
import re
from typing import Any

from sillo.exceptions import HTTPException

from kessi.container import Kessi
from kessi.control.environments.models import Environment

NAME = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
REGISTRY = "pawabase:environments"


class NoEnvironment(Exception):
    """No environment the key reaches fits the request. The message is safe to show the caller."""


def choose(environments: list[Environment], wanted: str | None, *, project_ref: str) -> Environment:
    """The environment a request means among those its key reaches.

    *wanted* is the name in the project (``production``), the old installation-wide name (``<ref>-production``), or nothing: the
    default environment, or the key's only one.
    """
    if not environments:
        raise NoEnvironment("this key no longer reaches any environment")
    if wanted and wanted != project_ref:
        short = wanted[len(project_ref) + 1:] if wanted.startswith(f"{project_ref}-") else wanted
        for environment in environments:
            if environment.name in (wanted, short):
                return environment
        raise NoEnvironment(f"this key does not reach environment {wanted!r}")
    for environment in environments:
        if environment.is_default:
            return environment
    if len(environments) == 1:
        return environments[0]
    raise NoEnvironment("this key reaches several environments and none is the project's default: name one (x-environment)")


def short_name(project_ref: str, name: str) -> str:
    """The name inside the project, given it or the old installation-wide name (``<ref>-production``)."""
    return name[len(project_ref) + 1:] if name.startswith(f"{project_ref}-") else name


def view(environment: Environment) -> dict[str, Any]:
    return {
        "id": environment.id,
        "name": environment.name,
        "is_default": environment.is_default,
        "project_name": environment.project_name,
        "settings": environment.settings or {},
        "created_at": environment.created_at.isoformat() if environment.created_at else None,
    }


async def publish(k: Kessi) -> None:
    """Rewrite the registry other services read."""
    if k.redis is None:
        return
    rows = await Environment.all()
    async with k.redis.pipeline(transaction=True) as pipe:
        pipe.delete(REGISTRY)
        for row in rows:
            pipe.hset(REGISTRY, row.name, json.dumps({"default": row.is_default, "settings": row.settings or {}}))
        await pipe.execute()


async def create(k: Kessi, name: str, *, project_name: str = "", auth: dict[str, Any] | None = None, settings: dict[str, Any] | None = None) -> Environment:
    if not NAME.fullmatch(name):
        raise HTTPException(status_code=422, detail="an environment name is lowercase letters, digits and dashes, starting with a letter")
    if await Environment.filter(name=name).exists():
        raise HTTPException(status_code=409, detail=f"environment {name!r} already exists")
    first = not await Environment.exists()
    environment = await Environment.create(name=name, project_name=project_name, auth=auth or {}, settings=settings or {}, is_default=first)
    await publish(k)
    await k.emit(name, "environment.created", {"environment": name})
    return environment


async def make_default(k: Kessi, environment: Environment) -> None:
    await Environment.exclude(id=environment.id).update(is_default=False)
    environment.is_default = True
    await environment.save(update_fields=["is_default", "updated_at"])
    await publish(k)


async def delete(k: Kessi, environment: Environment) -> None:
    """Remove an environment's registry entry. Its people go with it (every kessi row of the environment)."""
    if environment.is_default:
        heir = await Environment.exclude(id=environment.id).order_by("created_at").first()
        if heir is not None:
            heir.is_default = True
            await heir.save(update_fields=["is_default", "updated_at"])
    await environment.delete()
    k.configs.forget(environment.name)
    await publish(k)
    await k.emit(environment.name, "environment.deleted", {"environment": environment.name})
