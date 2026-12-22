"""Moving a project in from Supabase or Appwrite.

``POST /envs/{env}/imports`` reads the source and plans the move without changing anything; the answer lists what will
be made, every rule that needs a look and the ``.pwa`` that will be deployed. ``POST …/{id}/start`` runs it as a job (flowrun
calls control back at ``/internal/v1/imports/run``); ``GET …/{id}`` follows it. Starting a finished or failed run again copies
only what is missing.
"""

from __future__ import annotations

from typing import Any, Literal

from gatekit import actor, manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from control.container import control_of
from control.control.common import audit
from control.control.importer import runs
from control.control.importer.model import SourceError
from control.control.importer.models import ImportRun
from control.control.services import services_of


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


class JobCall(BaseModel):
    kind: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    attempt: int = 1


def register(r: Router) -> None:
    base = "/imports"

    async def find(run_id: str) -> ImportRun:
        run = await ImportRun.get_or_none(id=run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="no such move")
        return run

    @r.post(
        base,
        tags=["imports"],
        request_model=ImportCreate,
        summary="Read a Supabase or Appwrite project and plan moving it in (changes nothing)",
    )
    async def create(ctx: HttpContext, payload: ImportCreate):
        n = control_of(ctx)
        manage(ctx)
        credentials: dict[str, Any] = payload.credentials.model_dump(exclude_none=True)
        try:
            run = await runs.prepare(n, payload.source, credentials, actor=actor(ctx) or "")
        except (SourceError, runs.MoveError) as exc:
            raise _error(exc) from exc
        await audit(ctx, "import.planned", target=run.id, details={"source": payload.source})
        return created(runs.describe(run))

    @r.get(base, tags=["imports"], summary="Moves into this project, newest first")
    async def list_runs(ctx: HttpContext):
        manage(ctx)
        rows = await ImportRun.all().order_by("-created_at").limit(50)
        return {"imports": [runs.describe(row, full=False) for row in rows]}

    @r.get(f"{base}/{{run_id}}", tags=["imports"], summary="One move: what it found, its plan and progress")
    async def get_run(ctx: HttpContext, run_id: str):
        manage(ctx)
        return runs.describe(await find(run_id))

    @r.post(
        f"{base}/{{run_id}}/start",
        tags=["imports"],
        request_model=ImportStart,
        summary="Run the move (again, to copy what is missing)",
    )
    async def start(ctx: HttpContext, run_id: str, payload: ImportStart):
        manage(ctx)
        n = control_of(ctx)
        run = await find(run_id)

        async def dispatch(run: ImportRun) -> None:
            body = {
                "kind": "import.run",
                "payload": {"run": run.id},
                "dedupe_key": f"import:{run.id}:{run.updated_at.isoformat() if run.updated_at else ''}",
                "callback": n.settings.control_callback_url.rstrip("/") + "/internal/v1/imports/run",
            }
            await services_of(n).call("POST", "/internal/v1/jobs", service="flowrun", json=body)

        try:
            run = await runs.start(n, run, list(payload.parts) if payload.parts else None, dispatch=dispatch)
        except runs.MoveError as exc:
            raise _error(exc) from exc
        await audit(ctx, "import.started", target=run.id, details={"parts": run.parts})
        return runs.describe(run, full=False)

    @r.post(f"{base}/{{run_id}}/cancel", tags=["imports"], summary="Stop a running move")
    async def cancel(ctx: HttpContext, run_id: str):
        manage(ctx)
        run = await find(run_id)
        if run.state in ("queued", "running"):
            run.state = "cancelled"
            await run.save(update_fields=["state", "updated_at"])
            await audit(ctx, "import.cancelled", target=run.id)
        return runs.describe(run, full=False)

    @r.delete(f"{base}/{{run_id}}", tags=["imports"], summary="Forget a move and its keys")
    async def delete(ctx: HttpContext, run_id: str):
        manage(ctx)
        run = await find(run_id)
        if run.state in ("queued", "running"):
            raise HTTPException(status_code=409, detail="stop the move first")
        await run.delete()
        await audit(ctx, "import.deleted", target=run_id)
        return no_content()


def register_internal(r: Router) -> None:
    @r.post("/imports/run", request_model=JobCall, summary="flowrun runs a queued move (secret key)")
    async def run_job(ctx: HttpContext, payload: JobCall):
        run = await ImportRun.get_or_none(id=str(payload.payload.get("run") or ""))
        if run is None:
            return {"skipped": True}
        manage(ctx)
        return await runs.execute(control_of(ctx), run.id)
