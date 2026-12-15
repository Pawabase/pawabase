"""The agent service's Sillo application: project management and metrics behind an API key.

Every route is under ``/agent/v1`` except ``/health``. A key is sent as ``Authorization: Bearer pbag_…`` (or an ``apikey`` header); ``read`` keys
may only call GET routes. Errors are ``{"error": code, "message": …}`` with the status that fits.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, SilloApp, json

from pawabase_server import __version__
from pawabase_server.agent.service import jobs, keys, metrics
from pawabase_server.agent.service.errors import AgentError
from pawabase_server.agent.service.provision import Provisioner, translate
from pawabase_server.backup import central
from pawabase_server.core.service import DatabaseContext
from pawabase_server.db import platform_move, tenancy
from pawabase_server.db.database import (
    MIGRATIONS_MODULE,
    MODEL_MODULES,
    PlatformRecord,
    database_config,
)
from pawabase_server.db.models import Project
from pawabase_server.observability import traces
from pawabase_server.projects.manager import ProjectError
from pawabase_server.settings import Settings

logger = logging.getLogger("pawabase.agent.service")

PUBLIC = ("/health", "/docs", "/openapi.json")


class ExternalStorage(BaseModel):
    endpoint: str = Field(description="The S3 service, such as https://102.209.46.90:9000")
    bucket: str
    access_key: str
    secret_key: str = Field(
        description="Sealed with this installation's key as soon as it arrives; never shown again"
    )
    region: str = "us-east-1"
    ca_cert: str | None = Field(
        default=None, description="A PEM certificate: the only one trusted for this service"
    )


class ExternalData(BaseModel):
    """Where a project's data lives when it is not on this plane: a dedicated server of its own. Accepted only with
    ``PAWABASE_AGENT_ALLOW_EXTERNAL_DATA=true``. Without ``storage`` the project's files go to this plane's storage, like any project's;
    only its database is elsewhere."""

    database_url: str = Field(
        description="postgres://role:password@host:5432/database?ssl=require; sealed, and tested before it is bound"
    )
    storage: ExternalStorage | None = None


class ProjectCreate(BaseModel):
    id: str = Field(
        description="The caller's own id for the project (8 to 64 letters, digits, - or _); the names of its database, role and bucket come from it"
    )
    name: str
    slug: str
    limits: dict[str, Any] | None = None
    environment: str | None = Field(
        default=None, description="The first environment; the service's default when omitted"
    )
    return_keys: bool = Field(
        default=False, description="Put the new environment's API keys in the answer (shown once)"
    )
    owner: ProjectOwner | None = Field(default=None, description="The organisation that owns it (central backups are filed by it)")
    data: ExternalData | None = Field(
        default=None,
        description="The project's own database and storage, when they are not this plane's (a dedicated project)",
    )


class ProjectOwner(BaseModel):
    """Who the project belongs to, as the control plane knows it: central backups are filed by it."""

    ref: str = Field("", description="The control plane's id for the organisation")
    slug: str = Field("", description="Its short name (a folder name in the backup bucket)")
    name: str = Field("", description="What people call it")


class ProjectUpdate(BaseModel):
    name: str | None = None
    limits: dict[str, Any] | None = None
    owner: ProjectOwner | None = None


class BackupRequest(BaseModel):
    note: str = Field("", max_length=300)


#: Backups started by a request, kept so they are not collected while they run.
_backup_tasks: set[asyncio.Task] = set()


class EnvironmentCreate(BaseModel):
    slug: str
    return_keys: bool = False


def _minutes(ctx: HttpContext) -> int:
    try:
        return metrics.window_of(int(ctx.query_params.get("minutes", 60)))
    except ValueError:
        raise AgentError("minutes is a whole number", code="invalid") from None


_moves: list = []
app_record: Any = None


def build_router(settings: Settings, provisioner: Provisioner) -> Router:
    r = Router(prefix="/agent/v1")
    plane = provisioner.plane

    @r.get("/info", tags=["service"], summary="What this service is and what it can do")
    async def info(ctx: HttpContext):
        return {
            "service": "pawabase-agent",
            "version": __version__,
            "environment": settings.app_env,
            "database_host": settings.agent_database_host,
            "data_plane": {"database": plane.has_database, "storage": plane.has_storage},
            "seed_configured": bool(settings.agent_secret_seed),
            "key": {"name": ctx.state.agent_key.name, "role": ctx.state.agent_key.role},
        }

    @r.get("/check", tags=["service"], summary="Can the service reach its Postgres and S3?")
    async def check(ctx: HttpContext):
        return await plane.check()

    # ── projects ─────────────────────────────────────────────────────────

    @r.get("/projects", tags=["projects"], summary="List projects")
    async def list_projects(ctx: HttpContext):
        return {"data": await provisioner.listing()}

    @r.post(
        "/projects",
        tags=["projects"],
        request_model=ProjectCreate,
        summary="Create a project (safe to repeat)",
    )
    async def create_project(ctx: HttpContext, body: ProjectCreate):
        made = await provisioner.create(**body.model_dump(exclude={"owner"}))
        if body.owner and (body.owner.ref or body.owner.slug):
            await provisioner.update(body.id, owner=body.owner.model_dump())
        return json(made, status_code=201 if made["created"] else 200)

    @r.get("/projects/{ref}", tags=["projects"], summary="One project, with its environments")
    async def show_project(ctx: HttpContext, ref: str):
        return await provisioner.show(ref)

    @r.get("/projects/{ref}/status", tags=["projects"], summary="Is the project ready?")
    async def project_status(ctx: HttpContext, ref: str):
        return await provisioner.status(ref)

    @r.patch(
        "/projects/{ref}",
        tags=["projects"],
        request_model=ProjectUpdate,
        summary="Rename or change limits",
    )
    async def update_project(ctx: HttpContext, ref: str, body: ProjectUpdate):
        return await provisioner.update(
            ref, name=body.name, limits=body.limits, owner=body.owner.model_dump() if body.owner else None
        )

    @r.delete("/projects/{ref}", tags=["projects"], summary="Remove a project and all its data")
    async def delete_project(ctx: HttpContext, ref: str):
        return await provisioner.delete(ref)

    @r.post(
        "/projects/{ref}/environments",
        tags=["projects"],
        request_model=EnvironmentCreate,
        summary="Add an environment",
    )
    async def add_environment(ctx: HttpContext, ref: str, body: EnvironmentCreate):
        return json(
            await provisioner.add_environment(ref, body.slug, return_keys=body.return_keys),
            status_code=201,
        )

    @r.post(
        "/projects/{ref}/database/move",
        tags=["projects"],
        summary="Copy the project's database to another one, check the copy, and bind the project to it (maintenance meanwhile)",
    )
    async def move_database(ctx: HttpContext, ref: str):
        try:
            body = await ctx.json
        except ValueError as exc:
            raise AgentError("send JSON: {\"database_url\": \"postgres://…\"}", status=400, code="invalid") from exc
        url = str((body or {}).get("database_url") or "")
        if "://" not in url:
            raise AgentError("database_url is a database address (postgres://…)", status=422, code="invalid")
        return await provisioner.move_database(ref, url)

    @r.post(
        "/projects/{ref}/platform/move-in",
        tags=["projects"],
        summary="Move the project's platform data (environments, users, keys, activity) into its own database",
    )
    async def platform_move_in(ctx: HttpContext, ref: str):
        # A move takes longer than a request may (every row crosses to the project's database): it runs in the background, and a
        # second call answers "already" once it is done.
        project = await Project.filter(id=ref).first() or await Project.filter(slug=ref).first()
        if project is None:
            raise AgentError(f"no project {ref!r}", status=404, code="not_found")

        async def run() -> None:
            try:
                await app_record.ensure_context(None, lambda: platform_move.move_in(project.id))
            except Exception as error:  # noqa: BLE001
                logger.error("moving the platform of %s failed: %s", project.id, error)

        _moves.append(asyncio.create_task(run()))
        return json({"started": True, "project": project.id}, status_code=202)

    @r.post(
        "/projects/{ref}/platform/move-out",
        tags=["projects"],
        summary="Move the project's platform data back into this installation's database",
    )
    async def platform_move_out(ctx: HttpContext, ref: str):
        return await _platform_move(ref, platform_move.move_out)

    async def _platform_move(ref: str, move: Any) -> dict[str, Any]:
        project = await Project.filter(id=ref).first() or await Project.filter(slug=ref).first()
        if project is None:
            raise AgentError(f"no project {ref!r}", status=404, code="not_found")
        try:
            return await move(project.id)
        except platform_move.MoveError as error:
            raise AgentError(str(error), status=409, code="move_failed") from error

    # ── central database backups ─────────────────────────────────────────

    @r.get("/backups", tags=["backups"], summary="Every project's database backups: who owns what, newest first")
    async def list_backups(ctx: HttpContext):
        query = ctx.query_params
        return {
            "enabled": central.enabled(settings),
            "data": await central.listing(
                owner=str(query.get("owner") or ""),
                project=str(query.get("project") or ""),
                status=str(query.get("status") or ""),
                limit=min(int(query.get("limit") or 200), 1000),
            ),
        }

    @r.post(
        "/projects/{ref}/backups",
        tags=["backups"],
        request_model=BackupRequest,
        summary="Back the project's database up now (it runs in the background; the list shows it)",
    )
    async def take_backup(ctx: HttpContext, ref: str, body: BackupRequest):
        if not central.enabled(settings):
            raise AgentError("central backups are off on this plane", status=409, code="backups_off")
        try:
            project = await provisioner.manager.find(ref)
        except ProjectError as error:
            raise translate(error) from error
        task = asyncio.create_task(central.take(settings, project, trigger="manual", note=body.note, manager=provisioner.manager))
        _backup_tasks.add(task)
        task.add_done_callback(_backup_tasks.discard)
        return json({"started": True, "project": project.slug}, status_code=202)

    @r.get("/projects/{ref}/backups", tags=["backups"], summary="One project's database backups")
    async def project_backups(ctx: HttpContext, ref: str):
        try:
            project = await provisioner.manager.find(ref)
        except ProjectError as error:
            raise translate(error) from error
        return {"data": await central.listing(project=project.slug)}

    @r.get("/backups/{backup_id}", tags=["backups"], summary="One backup")
    async def one_backup(ctx: HttpContext, backup_id: str):
        try:
            return central.view(await central.find(backup_id))
        except central.BackupError as error:
            raise AgentError(str(error), status=404, code="not_found") from error

    @r.post("/backups/{backup_id}/verify", tags=["backups"], summary="Read a backup back, open it and read its contents")
    async def verify_backup(ctx: HttpContext, backup_id: str):
        try:
            return await central.verify(settings, await central.find(backup_id))
        except central.BackupError as error:
            raise AgentError(str(error), status=404, code="not_found") from error

    @r.post(
        "/projects/{ref}/database/release",
        tags=["projects"],
        summary="If the project's database has no tables: drop it, unbind the project and pause it (?check=1 only reports)",
    )
    async def release_database(ctx: HttpContext, ref: str):
        check = str(ctx.query_params.get("check") or "").lower() in ("1", "true", "yes")
        return await provisioner.release_database(ref, check=check)

    @r.post(
        "/projects/{ref}/database/archive",
        tags=["projects"],
        summary="Back the project's data up to storage (read back and pinned), unbind its database and pause it (?check=1 only reports)",
    )
    async def archive_database(ctx: HttpContext, ref: str):
        check = str(ctx.query_params.get("check") or "").lower() in ("1", "true", "yes")
        if str(ctx.query_params.get("async") or "").lower() in ("1", "true", "yes") and not check:
            return json(jobs.start(ref, "archive", lambda: provisioner.archive_database(ref, check=False)), status_code=202)
        return await provisioner.archive_database(ref, check=check)

    @r.post(
        "/projects/{ref}/database/resume",
        tags=["projects"],
        summary="Restore an archived project into a new empty database, bind it and lift the pause",
    )
    async def resume_database(ctx: HttpContext, ref: str):
        try:
            body = await ctx.json
        except ValueError as exc:
            raise AgentError("send JSON: {\"database_url\": \"postgres://…\"}", status=400, code="invalid") from exc
        url = str((body or {}).get("database_url") or "")
        if "://" not in url:
            raise AgentError("database_url is a database address (postgres://…)", status=422, code="invalid")
        backup_id = str((body or {}).get("backup_id") or "") or None
        if str(ctx.query_params.get("async") or "").lower() in ("1", "true", "yes"):
            return json(jobs.start(ref, "resume", lambda: provisioner.resume_database(ref, url, backup_id)), status_code=202)
        return await provisioner.resume_database(ref, url, backup_id)

    @r.get(
        "/projects/{ref}/database/job",
        tags=["projects"],
        summary="How the archive or resume started with ?async=1 is going: running, done (with its result) or failed",
    )
    async def database_job(ctx: HttpContext, ref: str):
        return jobs.read(ref)

    @r.post(
        "/projects/{ref}/database/rotate",
        tags=["projects"],
        summary="Re-assert the project's role with the seed's password and rebind to it",
    )
    async def rotate_database(ctx: HttpContext, ref: str):
        return await provisioner.rotate_database_password(ref)

    # ── metrics ──────────────────────────────────────────────────────────

    @r.get(
        "/metrics",
        tags=["metrics"],
        summary="Everything at once: projects, usage, errors, jobs, host",
    )
    async def overview(ctx: HttpContext):
        return await metrics.overview(settings, _minutes(ctx))

    @r.get("/metrics/host", tags=["metrics"], summary="CPU, memory, disk and load of the host")
    async def host(ctx: HttpContext):
        return await metrics.host(settings)

    @r.get(
        "/metrics/projects",
        tags=["metrics"],
        summary="Per project: usage, requests, error rate, failures",
    )
    async def project_metrics(ctx: HttpContext):
        return {"data": await metrics.projects(_minutes(ctx), plane)}

    @r.get(
        "/usage", tags=["metrics"], summary="Each project's usage this month so far, for billing"
    )
    async def project_usage(ctx: HttpContext):
        return await metrics.usage(plane, ref=ctx.query_params.get("project"))

    @r.get("/metrics/projects/{ref}", tags=["metrics"], summary="One project's numbers")
    async def one_project_metrics(ctx: HttpContext, ref: str):
        found = await metrics.projects(_minutes(ctx), plane, ref=ref)
        if not found:
            raise AgentError(f"no project {ref!r}", status=404, code="not_found")
        return found[0]

    @r.get(
        "/metrics/inactive",
        tags=["metrics"],
        summary="Ready projects that have had no requests for the last ?days= days (default 6), oldest first",
    )
    async def inactive_projects(ctx: HttpContext):
        days = max(1, min(int(ctx.query_params.get("days") or 6), 13))  # request logs are kept 14 days
        return {"days": days, "data": await metrics.inactive(days, plane)}

    @r.get("/metrics/errors", tags=["metrics"], summary="Error rates and the routes that fail most")
    async def error_metrics(ctx: HttpContext):
        return await metrics.errors(_minutes(ctx), env=ctx.query_params.get("env"))

    @r.get("/metrics/jobs", tags=["metrics"], summary="Jobs, flows, webhooks and workers")
    async def job_metrics(ctx: HttpContext):
        return await metrics.jobs(_minutes(ctx))

    @r.get(
        "/traces/failures",
        tags=["traces"],
        summary="Everything that failed across the platform, newest first: requests, jobs, flows, webhooks, mail",
    )
    async def trace_failures(ctx: HttpContext):
        q = ctx.query_params
        services = [s.strip() for s in (q.get("service") or "").split(",") if s.strip()] or None
        try:
            limit = int(q.get("limit", 100))
        except ValueError:
            raise AgentError("limit is a whole number", code="invalid") from None
        return await traces.failures(
            minutes=_minutes(ctx),
            after=q.get("after"),
            env=q.get("env"),
            project=q.get("project"),
            services=services,
            query=q.get("q"),
            limit=limit,
        )

    @r.get("/traces/top", tags=["traces"], summary="The failures that repeat most in the window")
    async def trace_top(ctx: HttpContext):
        q = ctx.query_params
        return {
            "data": await traces.top(
                minutes=_minutes(ctx), env=q.get("env"), project=q.get("project")
            )
        }

    @r.get(
        "/traces/{ref}",
        tags=["traces"],
        summary="One trace: a request id, or job:, flow:, event:, webhook: or mail: and an id",
    )
    async def trace_one(ctx: HttpContext, ref: str):
        try:
            return await traces.trace(ref)
        except traces.TraceNotFound:
            raise AgentError(
                f"nothing recorded for {ref!r}", status=404, code="not_found"
            ) from None

    @r.get("/metrics/prometheus", tags=["metrics"], summary="The overview as Prometheus text")
    async def prometheus(ctx: HttpContext):
        from sillo import text

        return text(metrics.prometheus(await metrics.overview(settings, _minutes(ctx))))

    return r


def authenticate(settings: Settings):
    """Dispatch middleware: a live key for everything outside :data:`PUBLIC`; ``read`` keys cannot change anything."""

    async def middleware(ctx: HttpContext, call_next):
        path = ctx.path
        if any(path == p or path.startswith(p + "/") for p in PUBLIC):
            return await call_next()
        header = ctx.headers.get("authorization", "")
        raw = header[7:] if header.lower().startswith("bearer ") else ctx.headers.get("apikey")
        key = await keys.authenticate(raw)
        if key is None:
            return json(
                {"error": "invalid_api_key", "message": "a live agent API key is required"},
                status_code=401,
            )
        if key.role != "admin" and ctx.method.upper() not in ("GET", "HEAD", "OPTIONS"):
            return json(
                {"error": "forbidden", "message": "this key can only read"}, status_code=403
            )
        ctx.state.agent_key = key
        return await call_next()

    return middleware


class AgentProjectLayer:
    """Runs ``/agent/v1/projects/{ref}/…`` in the platform database of that project (by id or slug)."""

    PREFIX = "/agent/v1/projects/"

    def __init__(self) -> None:
        self.app: Any = None

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        ref = path[len(self.PREFIX):].split("/")[0] if path.startswith(self.PREFIX) else ""
        if not ref or "/platform/" in path:  # moving a platform switches databases itself
            await self.app(scope, receive, send)
            return
        async with tenancy.use_core():
            project = await Project.filter(id=ref).first() or await Project.filter(slug=ref).first()
        async with tenancy.use_project(project.id if project else None):
            await self.app(scope, receive, send)


def create_agent_app(settings: Settings | None = None) -> SilloApp:
    settings = settings or Settings()
    provisioner = Provisioner(settings)
    app = SilloApp(
        title="Pawabase agent",
        description="Create and remove projects, and read how the installation is doing.",
        version=__version__,
        debug=settings.debug,
    )
    app.state["settings"] = settings
    app.state["provisioner"] = provisioner
    tenancy.configure(settings.master_key)
    app.install(PlatformRecord(database_config(settings), tuple(MODEL_MODULES)))
    app.state["record"].set_migrations(MIGRATIONS_MODULE)
    global app_record
    app_record = app.state["record"]

    # A call about one project runs where that project keeps its platform (db.tenancy); inside the database context, after the key check.
    app.use(AgentProjectLayer())
    app.use(authenticate(settings))
    # The key lookup needs the database context, so the context goes outside it (as in every Pawabase service).
    app.http_middleware[:] = [
        entry
        for entry in app.http_middleware
        if entry.kwargs.get("dispatch") != app.state["record"].ensure_context
    ]
    app.use(DatabaseContext(app.state["record"]))

    async def refusal(ctx: HttpContext, exc: AgentError):
        return json(exc.body(), status_code=exc.status)

    app.add_exception_handler(AgentError, refusal)

    async def health(ctx: HttpContext):
        return {"status": "ok", "service": "pawabase-agent", "version": __version__}

    app.get("/health", handler=health, name="health", exclude_from_schema=True)
    app.mount_router(build_router(settings, provisioner))
    return app


__all__ = ["create_agent_app"]
