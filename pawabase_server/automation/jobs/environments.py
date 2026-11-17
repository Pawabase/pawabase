"""Irreversible environment teardown, performed outside the request path."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tortoise import Tortoise, fields

from pawabase_server.automation.jobs.base import PawabaseJob
from pawabase_server.data.sql import quote
from pawabase_server.db.models import (
    AuditEntry,
    Environment,
    EventLog,
    FlowRun,
    JobRun,
    MailLog,
    RequestLog,
    Resource,
)
from pawabase_server.environments import keys
from pawabase_server.identity import backup as identity_backup

if TYPE_CHECKING:
    from pawabase_server.platform import Platform

#: Kept when an environment is deleted: the receipt of the deletion itself, and backups (a deleted environment can be restored).
KEEP_ON_PURGE = {"AuditEntry", "BackupSnapshot", "BackupSchedule"}


def _named_models() -> list[Any]:
    """Every model that names its environment in a plain ``env`` column rather than a foreign key (those go with the row)."""
    found = []
    for app in Tortoise.apps.values():
        for model in app.values():
            field = model._meta.fields_map.get("env")
            if (
                isinstance(field, fields.CharField)
                and not field.null
                and model.__name__ not in KEEP_ON_PURGE
            ):
                found.append(model)
    return found


class PurgeEnvironmentJob(PawabaseJob):
    """Delete all environment-owned data after a deliberate Studio confirmation."""

    queue = "default"
    tries = 3
    backoff = 5
    timeout = 300.0

    async def perform(self) -> dict[str, Any]:
        platform, _ = await self.environment()
        return await purge_environment(
            platform, self.env, requested_by=self.params.get("requested_by")
        )

    async def _empty_bucket(self, bucket: Any, prefix: str) -> int:
        return await empty_bucket(bucket, prefix)


async def purge_environment(
    platform: Platform, env: str, *, requested_by: Any = None
) -> dict[str, Any]:
    """Remove an environment and everything it owns: its tables, files, identities, logs and every record that names it.

    Used by the deletion job, and at once when a blueprint fails halfway through building a new environment.
    """
    state = await platform.state(env)
    environment = await Environment.filter(name=env).first()
    if environment is None:
        return {"environment": env, "already_deleted": True}

    resources = await Resource.filter(environment=environment).all()
    result: dict[str, Any] = {"resource_tables": 0, "storage_objects": 0}

    # Remove all application tables before deleting the resource definitions.
    # Resource table names are validated at creation and quote() validates again.
    source = await state.source()
    for resource in resources:
        await source.execute(f"DROP TABLE IF EXISTS {quote(source.dialect, resource.table)}")
        result["resource_tables"] += 1

    # Every bucket uses an environment-prefixed storage driver. Walk it
    # recursively so local and S3-backed environments are treated alike.
    for bucket_name in list(state.buckets):
        bucket = platform.storage.bucket(state, bucket_name, credential={"is_service": True})
        result["storage_objects"] += await empty_bucket(bucket, "")

    # Identities live in the same database but belong to the environment's users, not its definitions: purge them explicitly.
    result["identity"] = {"purged": await identity_backup.purge(env)}

    # Activity and audit entries do not FK to Environment. Delete them
    # explicitly so request, flow, mail and event history is not retained.
    for model in (RequestLog, FlowRun, EventLog, MailLog, JobRun, AuditEntry):
        await model.filter(env=env).delete()
    # So do the AI gateway, organizations, alarms, status page, machines and the rest that name the environment: a new
    # environment of the same name must not inherit them.
    for model in _named_models():
        await model.filter(env=env).delete()

    await keys.hand_on_default(environment)
    await environment.delete()
    platform.envs.forget(env)

    # A single receipt remains at the installation level, after all of the
    # environment's own logs have been removed.
    await AuditEntry.create(
        env=None,
        actor=requested_by,
        action="environment.purged",
        target=env,
        details=result,
    )
    return {"environment": env, **result}


async def empty_bucket(bucket: Any, prefix: str) -> int:
    deleted = 0
    cursor = ""
    while True:
        page = await bucket.page(prefix, cursor=cursor, limit=1000)
        for file in page.files:
            if await bucket.delete(file.key, signed=True):
                deleted += 1
        for child in page.prefixes:
            deleted += await empty_bucket(bucket, child)
        if not page.cursor:
            return deleted
        cursor = page.cursor
