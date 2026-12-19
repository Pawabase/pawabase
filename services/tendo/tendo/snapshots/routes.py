"""Backing up an environment to a file, and restoring from one."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from gatekit import actor, manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException
from sillo.responses import JSONResponse

from tendo.container import Tendo, tendo_of
from tendo.platform.ids import iso
from tendo.platform.services import ServiceError
from tendo.snapshots import document as backups
from tendo.snapshots import service as snapshots
from tendo.snapshots.models import BackupSchedule, BackupSnapshot


class RestoreRequest(BaseModel):
    backup: dict[str, Any] = Field(description="The document a backup produced.")
    include: list[str] | None = Field(default=None, description="Parts to restore: definitions, settings, users, data. Default: every part the file holds.")
    strategy: Literal["merge", "replace"] = Field(default="merge", description="merge adds and updates; replace first removes what the chosen parts hold.")
    dry_run: bool = Field(default=False, description="Report what would be restored; change nothing.")
    confirm: str | None = Field(default=None, description="For replace: the environment's name, typed out.")
    safety_snapshot: bool | None = Field(
        default=None, description="Save the environment as it is first, so the restore can be undone. Default: yes for replace, no for merge."
    )


class SnapshotBody(BaseModel):
    name: str = Field(default="", max_length=160)
    note: str = Field(default="", max_length=1000)
    include: list[str] | None = None


class SnapshotPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    note: str | None = Field(default=None, max_length=1000)
    pinned: bool | None = None


class SnapshotRestore(BaseModel):
    include: list[str] | None = None
    strategy: Literal["merge", "replace"] = "merge"
    dry_run: bool = False
    confirm: str | None = None
    safety_snapshot: bool = Field(default=True, description="Take a snapshot of the environment as it is, first.")


class ScheduleBody(BaseModel):
    enabled: bool = False
    frequency: Literal["hourly", "daily", "weekly"] = "daily"
    hour: int = Field(default=3, ge=0, le=23)
    weekday: int = Field(default=0, ge=0, le=6)
    keep_last: int = Field(default=7, ge=0, le=365)
    keep_days: int = Field(default=30, ge=0, le=3650)
    include: list[str] = Field(default_factory=list)


def dump(row: Any) -> dict[str, Any]:
    return {name: iso(getattr(row, name)) for name in row._meta.fields_map}


async def _environment(ctx: HttpContext, env: str) -> Tendo:
    manage(ctx, env)
    t = tendo_of(ctx)
    try:
        await t.services.environment(env)
    except ServiceError as exc:
        if exc.status == 404:
            raise HTTPException(status_code=404, detail=f"environment {env!r} not found") from exc
        raise
    return t


async def _restore(t: Tendo, ctx: HttpContext, env: str, document: dict[str, Any], parts: list[str], *, replace: bool, safety: bool, name: str) -> dict[str, Any]:
    saved = None
    if safety:
        saved = await snapshots.take(t, env, include=parts, trigger="before-restore", name=name)
        if saved.status != "complete":
            raise HTTPException(status_code=502, detail=f"the safety snapshot failed, so nothing was restored: {saved.error}")
    try:
        report = await backups.restore_backup(t, env, document, parts, replace=replace)
    except KeyError as exc:
        raise HTTPException(status_code=422, detail=f"the backup is malformed: missing {exc}") from exc
    except backups.BackupError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {**report, "safety_snapshot": saved.id if saved else None}


def register(r: Router) -> None:
    base = "/envs/{env}"

    @r.get(f"{base}/backup", tags=["backups"], summary="Download a backup of the environment")
    async def download(ctx: HttpContext, env: str):
        t = await _environment(ctx, env)
        try:
            parts = backups.parse_parts(ctx.query_params.get("include"))
            document = await backups.create_backup(t, env, parts)
        except backups.BackupError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await t.events.audit(env, "backup.created", target=env, actor=actor(ctx), details={"parts": parts, "summary": backups.summarise(document)})
        stamp = document["created_at"][:19].replace(":", "-")
        return JSONResponse(document, headers={"Content-Disposition": f'attachment; filename="{env}-{stamp}.pawabase-backup.json"'})

    @r.post(f"{base}/restore", tags=["backups"], request_model=RestoreRequest, summary="Restore an environment from a backup")
    async def restore(ctx: HttpContext, env: str, payload: RestoreRequest):
        t = await _environment(ctx, env)
        try:
            available = backups.verify(payload.backup)
            parts = backups.parse_parts(payload.include) if payload.include else available
        except backups.BackupError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        missing = [part for part in parts if part not in available]
        if missing:
            raise HTTPException(status_code=422, detail=f"the backup does not contain: {', '.join(missing)}")
        replace = payload.strategy == "replace"
        if payload.dry_run:
            return {
                "dry_run": True, "strategy": payload.strategy, "would_restore": parts, "contents": backups.summarise(payload.backup),
                "current": await backups.summarise_current(t, env), "source": payload.backup.get("source", {}),
            }  # fmt: skip
        if replace and payload.confirm != env:
            raise HTTPException(status_code=422, detail=f"replace removes what the chosen parts hold; set confirm to {env!r} to proceed")
        safety = payload.safety_snapshot if payload.safety_snapshot is not None else replace
        report = await _restore(t, ctx, env, payload.backup, parts, replace=replace, safety=safety, name="Before restoring a backup file")
        await t.events.audit(
            env, "backup.restored", target=env, actor=actor(ctx),
            details={"parts": parts, "strategy": payload.strategy, "from": payload.backup.get("source", {})},
        )  # fmt: skip
        return report

    async def find(env: str, snapshot_id: str) -> BackupSnapshot:
        row = await BackupSnapshot.get_or_none(id=snapshot_id, env=env)
        if row is None:
            raise HTTPException(status_code=404, detail="no such snapshot")
        return row

    @r.get(f"{base}/snapshots", tags=["backups"], summary="Saved backups and the schedule")
    async def list_snapshots(ctx: HttpContext, env: str):
        manage(ctx, env)
        schedule = await BackupSchedule.get_or_none(env=env)
        rows = list(await BackupSnapshot.filter(env=env).order_by("-id").limit(200))
        return {
            "data": [dump(row) for row in rows],
            "schedule": dump(schedule) if schedule else ScheduleBody().model_dump() | {"env": env},
            "stored_bytes": sum(row.size_bytes for row in rows),
            "health": snapshots.health(schedule, rows, datetime.now(UTC)),
        }

    @r.post(f"{base}/snapshots", tags=["backups"], request_model=SnapshotBody, summary="Take a snapshot now")
    async def take_snapshot(ctx: HttpContext, env: str, payload: SnapshotBody):
        t = await _environment(ctx, env)
        try:
            row = await snapshots.take(t, env, include=payload.include, name=payload.name, note=payload.note)
        except backups.BackupError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        await t.events.audit(env, "snapshot.taken", target=row.id, actor=actor(ctx), details={"status": row.status})
        return created(dump(row))

    @r.patch(f"{base}/snapshots/{{snapshot_id}}", tags=["backups"], request_model=SnapshotPatch, summary="Rename, annotate or pin a snapshot")
    async def patch_snapshot(ctx: HttpContext, env: str, snapshot_id: str, payload: SnapshotPatch):
        manage(ctx, env)
        row = await find(env, snapshot_id)
        for key, value in payload.model_dump(exclude_none=True).items():
            setattr(row, key, value)
        await row.save()
        return dump(row)

    @r.delete(f"{base}/snapshots/{{snapshot_id}}", tags=["backups"], summary="Delete a snapshot")
    async def delete_snapshot(ctx: HttpContext, env: str, snapshot_id: str):
        manage(ctx, env)
        t = tendo_of(ctx)
        await snapshots.remove(t, await find(env, snapshot_id))
        await t.events.audit(env, "snapshot.deleted", target=snapshot_id, actor=actor(ctx))
        return no_content()

    @r.post(f"{base}/snapshots/{{snapshot_id}}/verify", tags=["backups"], summary="Read a snapshot back and check it")
    async def verify_snapshot(ctx: HttpContext, env: str, snapshot_id: str):
        manage(ctx, env)
        return await snapshots.verify(tendo_of(ctx), await find(env, snapshot_id))

    @r.get(f"{base}/snapshots/{{snapshot_id}}/download", tags=["backups"], summary="Download a snapshot as a backup file")
    async def download_snapshot(ctx: HttpContext, env: str, snapshot_id: str):
        manage(ctx, env)
        row = await find(env, snapshot_id)
        try:
            document = await snapshots.read(tendo_of(ctx), row)
        except snapshots.SnapshotError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        stamp = row.created_at.strftime("%Y-%m-%dT%H-%M-%S")
        return JSONResponse(document, headers={"Content-Disposition": f'attachment; filename="{env}-{stamp}.pawabase-backup.json"'})

    @r.post(f"{base}/snapshots/{{snapshot_id}}/restore", tags=["backups"], request_model=SnapshotRestore, summary="Restore the environment from a snapshot")
    async def restore_snapshot(ctx: HttpContext, env: str, snapshot_id: str, payload: SnapshotRestore):
        t = await _environment(ctx, env)
        row = await find(env, snapshot_id)
        try:
            document = await snapshots.read(t, row)
            available = backups.verify(document)
            parts = backups.parse_parts(payload.include) if payload.include else available
        except (snapshots.SnapshotError, backups.BackupError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        missing = [part for part in parts if part not in available]
        if missing:
            raise HTTPException(status_code=422, detail=f"the snapshot does not contain: {', '.join(missing)}")
        replace = payload.strategy == "replace"
        if payload.dry_run:
            return {
                "dry_run": True, "strategy": payload.strategy, "would_restore": parts, "contents": backups.summarise(document),
                "current": await backups.summarise_current(t, env),
            }  # fmt: skip
        if replace and payload.confirm != env:
            raise HTTPException(status_code=422, detail=f"replace removes what the chosen parts hold; set confirm to {env!r} to proceed")
        report = await _restore(t, ctx, env, document, parts, replace=replace, safety=payload.safety_snapshot, name=f"Before restoring {row.name}")
        await t.events.audit(env, "snapshot.restored", target=snapshot_id, actor=actor(ctx), details={"parts": parts, "strategy": payload.strategy})
        return report

    @r.put(f"{base}/backup-schedule", tags=["backups"], request_model=ScheduleBody, summary="Set the automatic backup schedule")
    async def put_schedule(ctx: HttpContext, env: str, payload: ScheduleBody):
        manage(ctx, env)
        try:
            include = backups.parse_parts(payload.include) if payload.include else []
        except backups.BackupError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        values = {**payload.model_dump(), "include": include}
        schedule = await BackupSchedule.get_or_none(env=env)
        if schedule is None:
            schedule = await BackupSchedule.create(env=env, **values)
        else:
            for key, value in values.items():
                setattr(schedule, key, value)
            await schedule.save()
        await tendo_of(ctx).events.audit(env, "backup_schedule.saved", target=env, actor=actor(ctx), details={"enabled": payload.enabled})
        return dump(schedule)
