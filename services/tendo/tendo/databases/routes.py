"""The instance's database backups in Studio: the list, taking one, restoring one, the schedule and the log.

The backups are one set of every service's database (``databases.service``). Studio shows them on the project's page.
"""

from __future__ import annotations

from typing import Literal

from gatekit import actor, manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, no_content
from sillo.exceptions import HTTPException

from tendo.container import Tendo, tendo_of
from tendo.databases import restore as restoring
from tendo.databases import service
from tendo.databases.models import DatabaseBackup
from tendo.databases.schedule import (
    NOT_INCLUDED,
    allowance,
    clean_schedule,
    schedule_line,
    schedule_of,
)
from tendo.databases.tools import BackupError
from tendo.instance import project as projects
from tendo.instance.models import Project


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


def register(r: Router) -> None:
    base = "/database-backups"

    async def project_of(ctx: HttpContext) -> tuple[Tendo, Project]:
        manage(ctx)
        t = tendo_of(ctx)
        return t, await projects.current(t)

    def need_on(t: Tendo) -> None:
        if not service.enabled(t):
            raise HTTPException(status_code=409, detail="Database backups are not switched on for this installation.")

    async def find(project: Project, backup_id: str) -> DatabaseBackup:
        row = await DatabaseBackup.get_or_none(id=backup_id, project_id=project.id)
        if row is None or row.status == "deleted":
            raise HTTPException(status_code=404, detail="no such backup")
        return row

    @r.get(base, tags=["backups"], summary="A project's database backups, the schedule and whether it can be restored")
    async def list_backups(ctx: HttpContext):
        t, project = await project_of(ctx)
        rows = await DatabaseBackup.filter(project_id=project.id).exclude(status="deleted").order_by("-started_at").limit(200)
        return {
            "data": [service.view(row) | {"checked": row.verify_status} for row in rows],
            "health": await service.health(t, project),
            "plan": allowance(project),
            "schedule": schedule_of(t.settings, project),
            "busy": t.busy,
            "history_kept": sorted(restoring.history_tables()),
        }

    @r.post(base, tags=["backups"], request_model=TakeBody, summary="Back up the database now")
    async def take(ctx: HttpContext, payload: TakeBody):
        t, project = await project_of(ctx)
        need_on(t)
        if not allowance(project)["allowed"]:
            raise HTTPException(status_code=402, detail=NOT_INCLUDED)
        if t.busy:
            raise HTTPException(status_code=409, detail="A backup or restore is already running.")
        who = actor(ctx) or "Studio"
        t.spawn(lambda: service.take(t, trigger="manual", note=payload.note, actor=who))
        await t.events.audit("database-backup.started", target=project.id, actor=actor(ctx))
        return {"started": True}

    @r.get(f"{base}/log", tags=["backups"], summary="What happened to the backups: taken, failed, restored, removed")
    async def log(ctx: HttpContext):
        t, project = await project_of(ctx)
        return {"data": await service.log_listing(project.id), "busy": t.busy}

    @r.put(f"{base}/schedule", tags=["backups"], request_model=ScheduleBody, summary="When backups are taken and how long they are kept")
    async def save_schedule(ctx: HttpContext, payload: ScheduleBody):
        t, project = await project_of(ctx)
        try:
            clean = clean_schedule(t.settings, payload.model_dump(), project)
        except BackupError as error:
            raise HTTPException(status_code=402, detail=str(error)) from error
        project.details = {**(project.details or {}), "backup_schedule": clean}
        await project.save(update_fields=["details"])
        await service.log(
            project, "schedule", f"Schedule set: {schedule_line(clean)}, keeping {clean['keep_last']} and {clean['keep_days']} days",
            actor=actor(ctx) or "Studio",
        )  # fmt: skip
        await t.events.audit("database-backup.schedule", target=project.id, actor=actor(ctx), details=clean)
        return schedule_of(t.settings, project)

    @r.patch(f"{base}/{{backup_id}}", tags=["backups"], request_model=PinBody, summary="Keep a backup, or stop keeping it")
    async def pin(ctx: HttpContext, backup_id: str, payload: PinBody):
        _, project = await project_of(ctx)
        row = await find(project, backup_id)
        row.pinned = payload.pinned
        await row.save(update_fields=["pinned"])
        return service.view(row)

    @r.delete(f"{base}/{{backup_id}}", tags=["backups"], summary="Delete a backup")
    async def remove(ctx: HttpContext, backup_id: str):
        t, project = await project_of(ctx)
        row = await find(project, backup_id)
        await service.delete(t, row, actor=actor(ctx) or "Studio")
        await t.events.audit("database-backup.deleted", target=backup_id, actor=actor(ctx))
        return no_content()

    @r.post(f"{base}/{{backup_id}}/check", tags=["backups"], summary="Read a backup back and check it")
    async def check(ctx: HttpContext, backup_id: str):
        t, project = await project_of(ctx)
        need_on(t)
        return await service.verify(t, await find(project, backup_id), actor=actor(ctx) or "Studio")

    @r.post(
        f"{base}/{{backup_id}}/restore", tags=["backups"], request_model=RestoreBody,
        summary="Restore the database from a backup, leaving the logs as they are",
    )  # fmt: skip
    async def restore(ctx: HttpContext, backup_id: str, payload: RestoreBody):
        t, project = await project_of(ctx)
        need_on(t)
        row = await find(project, backup_id)
        if payload.dry_run:
            try:
                return await restoring.restore(t, row, dry_run=True, actor=actor(ctx) or "Studio")
            except BackupError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
        if payload.confirm != t.settings.project_ref:
            raise HTTPException(status_code=422, detail=f"Type the project's name ({t.settings.project_ref}) to confirm.")
        if t.busy:
            raise HTTPException(status_code=409, detail="A backup or restore is already running.")
        who = actor(ctx) or "Studio"
        t.spawn(lambda: restoring.restore(t, row, actor=who, safety_backup=payload.safety_backup))
        await t.events.audit("database-backup.restore", target=backup_id, actor=actor(ctx))
        return {"started": True}
