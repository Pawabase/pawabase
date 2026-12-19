"""Removing an environment's rows after kessi says it is gone."""

from __future__ import annotations

from typing import Any

from tortoise import Tortoise, fields

from hustl.definitions.models import DefinitionVersion
from hustl.jobs.base import PawabaseJob
from hustl.jobs.models import JobRun, QueuedJob

KEEP_ON_PURGE = {"DefinitionVersion"}


def _named_models() -> list[Any]:
    found = []
    for app in Tortoise.apps.values():
        for model in app.values():
            field = model._meta.fields_map.get("env")
            if isinstance(field, fields.CharField) and not field.null and model.__name__ not in KEEP_ON_PURGE:
                found.append(model)
    return found


class PurgeEnvironmentJob(PawabaseJob):
    """Delete hustl's rows of an environment that was deleted."""

    queue = "default"
    tries = 3
    backoff = 5
    timeout = 300.0

    async def perform(self) -> dict[str, Any]:
        platform, _ = await self.environment()
        return await purge_environment(platform, self.env)


async def purge_environment(platform: Any, env: str) -> dict[str, Any]:
    """Remove every hustl row that names *env*."""
    removed = 0
    for model in _named_models():
        removed += await model.filter(env=env).delete()
    await DefinitionVersion.filter(env=env).delete()
    await QueuedJob.filter(env=env).delete()
    await JobRun.filter(env=env).delete()
    platform.forget(env)
    return {"environment": env, "removed": removed}
