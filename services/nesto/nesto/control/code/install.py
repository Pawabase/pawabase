"""Building a whole app written in ``.pwa``: into new environments, or into one that is still empty."""

from __future__ import annotations

import re
import secrets
from typing import Any

from sillo.exceptions import HTTPException

from nesto.container import Nesto
from nesto.control.access import environments
from nesto.control.code import project
from nesto.control.code.models import CodeDeploy, CodeFile
from nesto.control.definitions.client import PlatformApi, problem_text, rows_of
from nesto.control.environments import limits, registry
from nesto.control.services import ServiceError

#: What an app builds when neither it nor the caller names environments.
DEFAULT_ENVIRONMENTS = ["development", "production"]
#: Definitions that mean an environment already holds an app.
APP_KINDS = ("resources", "policies", "flows", "routes", "buckets", "mail-templates", "schemas")


def refused(exc: project.DeployError) -> HTTPException:
    return HTTPException(status_code=422, detail={"message": exc.message, "code": exc.code, **(exc.details or {})})


def readable(files: dict[str, str], variables: dict[str, str]) -> dict[str, Any]:
    """What the files declare, or a 422 with their problems."""
    report = project.check(files, variables)
    if not report["ok"]:
        raise HTTPException(status_code=422, detail={"message": "the files have problems", "code": "invalid_code", "errors": report["errors"]})
    return report


async def new_environments(n: Nesto, names: list[str], *, env: str) -> dict[str, dict[str, str | None]]:
    """Make the empty environments an app is built into: each must be new. Returns each one's keys."""
    known = [e["name"] for e in await environments(n, env=env)]
    await limits.require_environment_capacity(n, env, len(names), used=len(known))
    for name in names:
        if not re.match(registry.CREATABLE, name):
            raise HTTPException(status_code=422, detail=f"invalid environment name {name!r}")
        registry.check_name(name, [*known, *names])
    taken = [name for name in names if name in known]
    if taken:
        raise HTTPException(status_code=409, detail=f"environment {taken[0]!r} already exists; installing only creates new environments")
    keys: dict[str, dict[str, str | None]] = {}
    for name in names:
        try:
            keys[name] = (await registry.create(n, name, env=env))["keys"]
        except ServiceError as exc:
            await discard(n, list(keys))
            raise HTTPException(status_code=exc.status, detail=problem_text(exc)) from exc
    return keys


async def discard(n: Nesto, names: list[str]) -> None:
    """Remove environments a failed install left half-built. Every service clears its own part when kessi says they are gone."""
    for name in names:
        await registry.delete(n, name)
        await CodeFile.filter(env=name).delete()
        await CodeDeploy.filter(env=name).delete()


async def has_definitions(n: Nesto, env: str) -> bool:
    api = PlatformApi(n, env)
    for path in APP_KINDS:
        if rows_of(await api.call("GET", path)):
            return True
    return False


async def into_new(n: Nesto, files: dict[str, str], variables: dict[str, str], names: list[str], *, env: str, actor: str) -> dict[str, Any]:
    """Create each environment and deploy into it. If one fails, all are removed. Sample rows (``seed``) go into the first only."""
    keys = await new_environments(n, names, env=env)
    revealed: dict[str, Any] = {}
    try:
        for index, name in enumerate(names):
            result = await project.deploy(n, name, files, variables=variables, actor=actor, note="install", seed=index == 0)
            if result["revealed"]:
                revealed[name] = result["revealed"]
    except project.DeployError as exc:
        # Half-built environments are worse than none: remove them and say where it failed.
        await discard(n, names)
        raise refused(exc) from exc
    except Exception:
        await discard(n, names)
        raise
    return {"keys": keys, "revealed": revealed}


async def into_empty(n: Nesto, env: str, files: dict[str, str], variables: dict[str, str], *, actor: str) -> dict[str, Any]:
    """Deploy into *env*, after a rehearsal in a scratch environment, so an app that fails leaves *env* as it was."""
    if await has_definitions(n, env):
        raise HTTPException(status_code=409, detail=f"environment {env!r} already has an app in it; install into an empty environment")
    scratch = f"bp-{secrets.token_hex(5)}"
    await registry.create(n, scratch, env=env, default_keys=False)
    try:
        # The scratch environment takes this one's per-environment values.
        await project.deploy(n, scratch, files, variables=project.values_for(files, env, variables), note="rehearsal")
    except project.DeployError as exc:
        raise refused(exc) from exc
    finally:
        await discard(n, [scratch])
    try:
        return await project.deploy(n, env, files, variables=variables, actor=actor, note="install")
    except project.DeployError as exc:
        raise refused(exc) from exc
