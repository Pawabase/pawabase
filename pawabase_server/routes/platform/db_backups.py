"""A project's database backups in Studio: the list, taking one, restoring one, the schedule and the log.

The backups are the central ones (``backup.central``): one ``pg_dump`` of the project's whole database. An environment's page shows
those of its project, because one database holds all of a project's environments.
"""

from __future__ import annotations

import asyncio
from typing import Any, Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, no_content
from sillo.exceptions import HTTPException

from pawabase_server.backup import central
from pawabase_server.data import drift
from pawabase_server.db.models import DatabaseBackup, Environment, Project
from pawabase_server.environments.state import bump
from pawabase_server.platform import Platform
from pawabase_server.routes.common import MANAGE, actor, audit, get_environment

#: Background work kept alive until it ends (a bare task can be collected before it finishes).
_tasks: set[asyncio.Task] = set()


class TakeBody(BaseModel):
    note: str = Field(default="", max_length=300)


class RestoreBody(BaseModel):
    confirm: str = Field(default="", description="The environment's name, typed out.")
    dry_run: bool = False
    safety_backup: bool = True


class PinBody(BaseModel):
    pinned: bool


class ScheduleBody(BaseModel):
    enabled: bool = True
    frequency: Literal["hourly", "daily", "weekly"] = "daily"
    hour: int = Field(default=3, ge=0, le=23)
    weekday: int = Field(default=0, ge=0, le=6)
    keep_last: int = Field(default=3, ge=1, le=365)
    keep_days: int = Field(default=14, ge=1, le=3650)


def _spawn(coro: Any) -> None:
    task = asyncio.create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def register(r: Router, platform: Platform) -> None:
    base = "/envs/{env}/database-backups"

    async def project_of(env: str) -> tuple[Environment, Project]:
        environment = await get_environment(env)
        project = await Project.get_or_none(id=environment.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="this environment has no project")
        return environment, project

    def need_on() -> None:
        if not central.enabled(platform.settings):
            raise HTTPException(
                status_code=409,
                detail="Database backups are not switched on for this installation.",
            )

    async def after_restore(project: Project, who: str) -> None:
        """The restored database may not match what is running: reload every environment, then check each table against its
        definition, run the migrations that are safe, and put what is left on the record (and in the notifications)."""
        for each in await Environment.filter(project_id=project.id):
            try:
                await bump(each.id)
                drift.forget(each.name)
                result = await drift.heal(platform, each.name, actor=who, origin="restore")
            except Exception as error:  # noqa: BLE001 - the restore itself worked; say that the check did not
                await central.log(
                    project,
                    "restore",
                    f"The check after the restore could not run for {each.name}: {str(error)[:200]}",
                    level="warn",
                    actor=who,
                )
                continue
            left = len(result["review"]) + len(result["external"]) + len(result["failed"])
            words = [f"{result['in_sync']} of {result['total']} tables match their definitions"]
            if result["migrated"]:
                words.append(f"migrated {', '.join(result['migrated'][:5])}")
            if left:
                words.append(f"{left} need a look in Migrations")
            await central.log(
                project,
                "restore",
                f"Checked {each.name} after the restore: " + "; ".join(words),
                level="warn" if left else "ok",
                actor=who,
                detail=result,
            )

    async def find(project: Project, backup_id: str) -> DatabaseBackup:
        row = await DatabaseBackup.get_or_none(id=backup_id, project_id=project.id)
        if row is None or row.status == "deleted":
            raise HTTPException(status_code=404, detail="no such backup")
        return row

    @r.get(
        base,
        auth=MANAGE,
        tags=["backups"],
        summary="A project's database backups, the schedule and whether it can be restored",
    )
    async def list_backups(ctx: HttpContext, env: str):
        _, project = await project_of(env)
        rows = (
            await DatabaseBackup.filter(project_id=project.id)
            .exclude(status="deleted")
            .order_by("-started_at")
            .limit(200)
        )
        return {
            "data": [central.view(row) | {"checked": row.verify_status} for row in rows],
            "health": await central.health(platform.settings, project),
            "plan": central.allowance(project),
            "schedule": central.schedule_of(platform.settings, project),
            "busy": project.id in central._running,
            "history_kept": sorted(central.history_tables()),
        }

    @r.post(
        base,
        auth=MANAGE,
        tags=["backups"],
        request_model=TakeBody,
        summary="Back up the database now",
    )
    async def take(ctx: HttpContext, env: str, body: TakeBody):
        _, project = await project_of(env)
        need_on()
        if not central.allowance(project)["allowed"]:
            raise HTTPException(status_code=402, detail=central.NOT_INCLUDED)
        if project.id in central._running:
            raise HTTPException(status_code=409, detail="A backup or restore is already running.")
        who = actor(ctx) or "Studio"

        async def work() -> None:
            await central.take(
                platform.settings, project, trigger="manual", note=body.note, actor=who
            )

        _spawn(work())
        await audit(ctx, "database-backup.started", env=env, target=project.id)
        return {"started": True}

    @r.get(
        f"{base}/log",
        auth=MANAGE,
        tags=["backups"],
        summary="What happened to the backups: taken, failed, restored, removed",
    )
    async def log(ctx: HttpContext, env: str):
        _, project = await project_of(env)
        return {
            "data": await central.log_listing(project.id),
            "busy": project.id in central._running,
        }

    @r.put(
        f"{base}/schedule",
        auth=MANAGE,
        tags=["backups"],
        request_model=ScheduleBody,
        summary="When backups are taken and how long they are kept",
    )
    async def save_schedule(ctx: HttpContext, env: str, body: ScheduleBody):
        _, project = await project_of(env)
        try:
            clean = central.clean_schedule(platform.settings, body.model_dump(), project)
        except central.BackupError as error:
            raise HTTPException(status_code=402, detail=str(error)) from error
        project.details = {**(project.details or {}), "backup_schedule": clean}
        await project.save()
        await central.log(
            project,
            "schedule",
            f"Schedule set: {central.schedule_line(clean)}, keeping {clean['keep_last']} and {clean['keep_days']} days",
            actor=actor(ctx) or "Studio",
        )
        await audit(ctx, "database-backup.schedule", env=env, target=project.id, details=clean)
        return central.schedule_of(platform.settings, project)

    @r.patch(
        f"{base}/{{backup_id}}",
        auth=MANAGE,
        tags=["backups"],
        request_model=PinBody,
        summary="Keep a backup, or stop keeping it",
    )
    async def pin(ctx: HttpContext, env: str, backup_id: str, body: PinBody):
        _, project = await project_of(env)
        row = await find(project, backup_id)
        row.pinned = body.pinned
        await row.save()
        return central.view(row)

    @r.delete(f"{base}/{{backup_id}}", auth=MANAGE, tags=["backups"], summary="Delete a backup")
    async def remove(ctx: HttpContext, env: str, backup_id: str):
        _, project = await project_of(env)
        row = await find(project, backup_id)
        await central.delete(platform.settings, row, actor=actor(ctx) or "Studio")
        await audit(ctx, "database-backup.deleted", env=env, target=backup_id)
        return no_content()

    @r.post(
        f"{base}/{{backup_id}}/check",
        auth=MANAGE,
        tags=["backups"],
        summary="Read a backup back and check it",
    )
    async def check(ctx: HttpContext, env: str, backup_id: str):
        _, project = await project_of(env)
        need_on()
        row = await find(project, backup_id)
        return await central.verify(platform.settings, row, actor=actor(ctx) or "Studio")

    @r.post(
        f"{base}/{{backup_id}}/restore",
        auth=MANAGE,
        tags=["backups"],
        request_model=RestoreBody,
        summary="Restore the database from a backup, leaving the logs as they are",
    )
    async def restore(ctx: HttpContext, env: str, backup_id: str, body: RestoreBody):
        environment, project = await project_of(env)
        need_on()
        row = await find(project, backup_id)
        if body.dry_run:
            try:
                return await central.restore(
                    platform.settings, row, dry_run=True, actor=actor(ctx) or "Studio"
                )
            except central.BackupError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
        if body.confirm != env:
            raise HTTPException(
                status_code=422, detail=f"Type the environment's name ({env}) to confirm."
            )
        if project.id in central._running:
            raise HTTPException(status_code=409, detail="A backup or restore is already running.")
        who = actor(ctx) or "Studio"

        async def work() -> None:
            try:
                await central.restore(
                    platform.settings, row, actor=who, safety_backup=body.safety_backup
                )
            except Exception:  # noqa: BLE001 - the failure is in the log, where the page reads it
                return
            await after_restore(project, who)

        _spawn(work())
        await audit(ctx, "database-backup.restore", env=env, target=backup_id)
        return {"started": True, "environment": environment.name}
