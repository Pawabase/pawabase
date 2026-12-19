"""The agent service's routes: this instance's project, its backups, archive and resume, and the metrics, behind an agent key.

Every route is under ``/agent/v1`` except ``/health`` and ``/healthz``. Creating, moving and pooling many projects is left out: one
instance is one project.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, json, text

from tendo import VERSION
from tendo.container import tendo_of
from tendo.databases import service as backups
from tendo.databases.tools import BackupError
from tendo.instance import archive, jobs
from tendo.instance import project as projects
from tendo.metrics import service as metrics
from tendo.platform.errors import AgentError
from tendo.station.executor import database_ok


class ProjectUpdate(BaseModel):
    name: str | None = None
    limits: dict[str, Any] | None = None
    owner: dict[str, Any] | None = None


class BackupRequest(BaseModel):
    note: str = Field("", max_length=300)


class EnvironmentCreate(BaseModel):
    slug: str
    return_keys: bool = False


def _minutes(ctx: HttpContext) -> int:
    try:
        return metrics.window_of(int(ctx.query_params.get("minutes", 60)))
    except ValueError:
        raise AgentError("minutes is a whole number", code="invalid") from None


def register(r: Router) -> None:
    @r.get("/info", tags=["service"], summary="What this service is and what it can do")
    async def info(ctx: HttpContext):
        t = tendo_of(ctx)
        caller = ctx.scope.get("tendo.caller") or {}
        return {
            "service": "tendo",
            "version": VERSION,
            "environment": t.settings.app_env,
            "project": t.settings.project_ref,
            "data_plane": {"database": bool(t.settings.database_admin_url), "storage": t.has_store},
            "key": {"name": caller.get("name"), "role": caller.get("role")},
        }

    @r.get("/check", tags=["service"], summary="Can the service reach its Postgres and S3?")
    async def check(ctx: HttpContext):
        return await metrics.check(tendo_of(ctx))

    @r.get("/projects", tags=["projects"], summary="The project this instance serves")
    async def list_projects(ctx: HttpContext):
        return {"data": [projects.view(await projects.current(tendo_of(ctx)))]}

    @r.get("/projects/{ref}", tags=["projects"], summary="The project, with its environments")
    async def show_project(ctx: HttpContext, ref: str):
        t = tendo_of(ctx)
        projects.check_ref(t, ref)
        return await projects.show(t)

    @r.get("/projects/{ref}/status", tags=["projects"], summary="Is the project ready?")
    async def project_status(ctx: HttpContext, ref: str):
        t = tendo_of(ctx)
        projects.check_ref(t, ref)
        return await projects.status(t, database=await database_ok(t))

    @r.patch("/projects/{ref}", tags=["projects"], request_model=ProjectUpdate, summary="Rename or change limits")
    async def update_project(ctx: HttpContext, ref: str, payload: ProjectUpdate):
        t = tendo_of(ctx)
        projects.check_ref(t, ref)
        return await projects.update(t, name=payload.name, limits=payload.limits, owner=payload.owner)

    @r.post("/projects/{ref}/environments", tags=["projects"], request_model=EnvironmentCreate, summary="Add an environment")
    async def add_environment(ctx: HttpContext, ref: str, payload: EnvironmentCreate):
        t = tendo_of(ctx)
        projects.check_ref(t, ref)
        made = await projects.create_environment(t, payload.slug, keys=payload.return_keys)
        return json(made, status_code=201 if made.get("created") else 200)

    @r.get("/backups", tags=["backups"], summary="This instance's database backups, newest first")
    async def list_backups(ctx: HttpContext):
        t = tendo_of(ctx)
        query = ctx.query_params
        return {
            "enabled": backups.enabled(t),
            "data": await backups.listing(
                owner=str(query.get("owner") or ""),
                project=str(query.get("project") or ""),
                status=str(query.get("status") or ""),
                limit=min(int(query.get("limit") or 200), 1000),
            ),
        }

    @r.post("/projects/{ref}/backups", tags=["backups"], request_model=BackupRequest, summary="Back the instance up now")
    async def take_backup(ctx: HttpContext, ref: str, payload: BackupRequest):
        t = tendo_of(ctx)
        projects.check_ref(t, ref)
        if not backups.enabled(t):
            raise AgentError("central backups are off on this plane", status=409, code="backups_off")
        t.spawn(lambda: backups.take(t, trigger="manual", note=payload.note, actor="agent"))
        return json({"started": True, "project": (await projects.row(t)).slug}, status_code=202)

    @r.get("/projects/{ref}/backups", tags=["backups"], summary="This project's database backups")
    async def project_backups(ctx: HttpContext, ref: str):
        t = tendo_of(ctx)
        projects.check_ref(t, ref)
        return {"data": await backups.listing(project=(await projects.row(t)).slug)}

    @r.get("/backups/{backup_id}", tags=["backups"], summary="One backup")
    async def one_backup(ctx: HttpContext, backup_id: str):
        try:
            return backups.view(await backups.find(backup_id))
        except BackupError as error:
            raise AgentError(str(error), status=404, code="not_found") from error

    @r.post("/backups/{backup_id}/verify", tags=["backups"], summary="Read a backup back, open it and read its contents")
    async def verify_backup(ctx: HttpContext, backup_id: str):
        t = tendo_of(ctx)
        try:
            return await backups.verify(t, await backups.find(backup_id))
        except BackupError as error:
            raise AgentError(str(error), status=404, code="not_found") from error

    @r.post("/projects/{ref}/database/archive", tags=["projects"], summary="Back the instance up, pin the copy and pause it")
    async def archive_database(ctx: HttpContext, ref: str):
        t = tendo_of(ctx)
        check = str(ctx.query_params.get("check") or "").lower() in ("1", "true", "yes")
        if str(ctx.query_params.get("async") or "").lower() in ("1", "true", "yes") and not check:
            return json(jobs.start(ref, "archive", lambda: t.in_db(lambda: archive.archive_database(t, ref, check=False))), status_code=202)
        return await archive.archive_database(t, ref, check=check)

    @r.post("/projects/{ref}/database/resume", tags=["projects"], summary="Restore an archived instance and lift the pause")
    async def resume_database(ctx: HttpContext, ref: str):
        t = tendo_of(ctx)
        try:
            body = await ctx.json
        except ValueError:
            body = {}
        url = str((body or {}).get("database_url") or "")
        backup_id = str((body or {}).get("backup_id") or "") or None
        if str(ctx.query_params.get("async") or "").lower() in ("1", "true", "yes"):
            return json(jobs.start(ref, "resume", lambda: t.in_db(lambda: archive.resume_database(t, ref, url, backup_id))), status_code=202)
        return await archive.resume_database(t, ref, url, backup_id)

    @r.get("/projects/{ref}/database/job", tags=["projects"], summary="How the archive or resume started with ?async=1 is going")
    async def database_job(ctx: HttpContext, ref: str):
        return jobs.read(ref)

    @r.get("/metrics", tags=["metrics"], summary="Everything at once: the project, usage, errors, jobs, host")
    async def overview(ctx: HttpContext):
        return await metrics.overview(tendo_of(ctx), _minutes(ctx))

    @r.get("/metrics/host", tags=["metrics"], summary="CPU, memory, disk and load of the host")
    async def host(ctx: HttpContext):
        t = tendo_of(ctx)
        return await metrics.host(t.settings, started=t.started)

    @r.get("/metrics/projects", tags=["metrics"], summary="This project: usage, requests, error rate, failures")
    async def project_metrics(ctx: HttpContext):
        return {"data": await metrics.projects_metrics(tendo_of(ctx), _minutes(ctx))}

    @r.get("/usage", tags=["metrics"], summary="This project's usage this month so far, for billing")
    async def project_usage(ctx: HttpContext):
        return await metrics.usage(tendo_of(ctx), ref=ctx.query_params.get("project"))

    @r.get("/metrics/projects/{ref}", tags=["metrics"], summary="This project's numbers")
    async def one_project_metrics(ctx: HttpContext, ref: str):
        found = await metrics.projects_metrics(tendo_of(ctx), _minutes(ctx), ref=ref)
        if not found:
            raise AgentError(f"no project {ref!r}", status=404, code="not_found")
        return found[0]

    @r.get("/metrics/errors", tags=["metrics"], summary="Error rates and the routes that fail most")
    async def error_metrics(ctx: HttpContext):
        return await metrics.errors(tendo_of(ctx), _minutes(ctx), env=ctx.query_params.get("env"))

    @r.get("/metrics/jobs", tags=["metrics"], summary="Jobs, flows, webhooks and workers")
    async def job_metrics(ctx: HttpContext):
        return await metrics.jobs(tendo_of(ctx), _minutes(ctx))

    @r.get("/traces/failures", tags=["traces"], summary="Everything that failed across the platform, newest first")
    async def trace_failures(ctx: HttpContext):
        q = ctx.query_params
        try:
            limit = int(q.get("limit", 100))
        except ValueError:
            raise AgentError("limit is a whole number", code="invalid") from None
        return await metrics.traces(
            tendo_of(ctx), "failures", minutes=_minutes(ctx), after=q.get("after"), env=q.get("env"),
            project=q.get("project"), service=q.get("service"), q=q.get("q"), limit=limit,
        ) or {"data": []}

    @r.get("/traces/top", tags=["traces"], summary="The failures that repeat most in the window")
    async def trace_top(ctx: HttpContext):
        q = ctx.query_params
        found = await metrics.traces(tendo_of(ctx), "top", minutes=_minutes(ctx), env=q.get("env"), project=q.get("project"))
        return found if isinstance(found, dict) else {"data": found or []}

    @r.get("/traces/{ref}", tags=["traces"], summary="One trace")
    async def trace_one(ctx: HttpContext, ref: str):
        found = await metrics.traces(tendo_of(ctx), ref)
        if found is None:
            raise AgentError(f"nothing recorded for {ref!r}", status=404, code="not_found")
        return found

    @r.get("/metrics/prometheus", tags=["metrics"], summary="The overview as Prometheus text")
    async def prometheus(ctx: HttpContext):
        return text(metrics.prometheus(await metrics.overview(tendo_of(ctx), _minutes(ctx))))
