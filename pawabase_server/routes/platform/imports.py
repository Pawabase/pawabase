"""Moving a project in from Supabase or Appwrite (``importer/``).

``POST /envs/{env}/imports`` reads the source and plans the move without changing anything; the answer lists what will
be made, every rule that needs a look and the ``.pwa`` that will be deployed. ``POST …/{id}/start`` runs it as a job;
``GET …/{id}`` follows it. Starting a finished or failed run again copies only what is missing.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from pawabase_server.automation.jobs.importer import RunImportJob
from pawabase_server.db.models import ImportRun
from pawabase_server.importer import runs
from pawabase_server.importer.model import SourceError
from pawabase_server.platform import Platform
from pawabase_server.routes.common import MANAGE, actor, audit, get_environment


class ImportCredentials(BaseModel):
    """What the source platform needs to be read. Kept sealed until the move is done, then cleared."""

    database_url: str | None = Field(
        default=None,
        description="Supabase: the project's Postgres connection string (Project settings → Database).",
    )
    project_url: str | None = Field(
        default=None, description="Supabase: https://<ref>.supabase.co, to download files."
    )
    service_role_key: str | None = Field(
        default=None, description="Supabase: the service role key, to download files."
    )
    access_token: str | None = Field(
        default=None,
        description="Supabase: a personal access token, to read the auth settings from the Management API.",
    )
    schemas: list[str] | None = Field(
        default=None, description="Supabase: the schemas whose tables move (default: public)."
    )
    endpoint: str | None = Field(
        default=None,
        description="Appwrite: the API endpoint, such as https://cloud.appwrite.io/v1.",
    )
    project_id: str | None = Field(default=None, description="Appwrite: the project id.")
    api_key: str | None = Field(
        default=None,
        description="Appwrite: an API key that can read databases, documents, users, teams, buckets and files.",
    )


class ImportCreate(BaseModel):
    source: Literal["supabase", "appwrite"] = Field(description="The platform the project is on.")
    credentials: ImportCredentials = Field(description="How to read it.")


class ImportStart(BaseModel):
    parts: list[Literal["definitions", "users", "data", "files", "settings"]] | None = Field(
        default=None,
        description="What to move: definitions (tables, rules, buckets, auth settings), users, data (rows), files, "
        "settings (OAuth client secrets). Default: all of them.",
    )


def _error(exc: Exception) -> HTTPException:
    if isinstance(exc, runs.MoveError):
        return HTTPException(status_code=exc.status, detail={"message": str(exc), "code": exc.code})
    return HTTPException(status_code=422, detail={"message": str(exc), "code": "source_unreadable"})


def register(r: Router, platform: Platform) -> None:
    base = "/envs/{env}/imports"

    async def find(env: str, run_id: str) -> ImportRun:
        run = await ImportRun.get_or_none(id=run_id, env=env)
        if run is None:
            raise HTTPException(status_code=404, detail="no such move")
        return run

    async def dispatch(run: ImportRun) -> None:
        await platform.dispatch(RunImportJob, env=run.env, target=run.id, source="api", run=run.id)

    @r.post(
        base,
        auth=MANAGE,
        tags=["imports"],
        request_model=ImportCreate,
        summary="Read a Supabase or Appwrite project and plan moving it in (changes nothing)",
    )
    async def create(ctx: HttpContext, env: str, body: ImportCreate):
        await get_environment(env)
        credentials: dict[str, Any] = body.credentials.model_dump(exclude_none=True)
        try:
            run = await runs.prepare(
                platform, env, body.source, credentials, actor=actor(ctx) or ""
            )
        except (SourceError, runs.MoveError) as exc:
            raise _error(exc) from exc
        await audit(ctx, "import.planned", env=env, target=run.id, details={"source": body.source})
        return created(runs.describe(run))

    @r.get(base, auth=MANAGE, tags=["imports"], summary="Moves into this environment, newest first")
    async def list_runs(ctx: HttpContext, env: str):
        rows = await ImportRun.filter(env=env).order_by("-created_at").limit(50)
        return {"imports": [runs.describe(row, full=False) for row in rows]}

    @r.get(
        f"{base}/{{run_id}}",
        auth=MANAGE,
        tags=["imports"],
        summary="One move: what it found, its plan and progress",
    )
    async def get_run(ctx: HttpContext, env: str, run_id: str):
        return runs.describe(await find(env, run_id))

    @r.post(
        f"{base}/{{run_id}}/start",
        auth=MANAGE,
        tags=["imports"],
        request_model=ImportStart,
        summary="Run the move (again, to copy what is missing)",
    )
    async def start(ctx: HttpContext, env: str, run_id: str, body: ImportStart):
        run = await find(env, run_id)
        try:
            run = await runs.start(
                platform, run, list(body.parts) if body.parts else None, dispatch=dispatch
            )
        except runs.MoveError as exc:
            raise _error(exc) from exc
        await audit(ctx, "import.started", env=env, target=run.id, details={"parts": run.parts})
        return runs.describe(run, full=False)

    @r.post(
        f"{base}/{{run_id}}/cancel", auth=MANAGE, tags=["imports"], summary="Stop a running move"
    )
    async def cancel(ctx: HttpContext, env: str, run_id: str):
        run = await find(env, run_id)
        if run.state in ("queued", "running"):
            run.state = "cancelled"
            await run.save(update_fields=["state", "updated_at"])
            await audit(ctx, "import.cancelled", env=env, target=run.id)
        return runs.describe(run, full=False)

    @r.delete(
        f"{base}/{{run_id}}", auth=MANAGE, tags=["imports"], summary="Forget a move and its keys"
    )
    async def delete(ctx: HttpContext, env: str, run_id: str):
        run = await find(env, run_id)
        if run.state in ("queued", "running"):
            raise HTTPException(status_code=409, detail="stop the move first")
        await run.delete()
        await audit(ctx, "import.deleted", env=env, target=run_id)
        return no_content()
