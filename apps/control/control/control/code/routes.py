"""The environment as ``.pwa`` code: read it, see what deploying changes, deploy it, undo it, or build a whole app from it."""

from __future__ import annotations

import re
from typing import Any

from gatekit import actor, manage, require_service
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from control.container import control_of
from control.control.code import install, project
from control.control.code.assist import Project, complete
from control.control.code.files import code_files
from control.control.code.models import CodeDeploy
from control.control.common import audit
from control.control.definitions.client import PlatformApi, rows_of
from control.control.services import ServiceError


class CodeFiles(BaseModel):
    files: dict[str, str] = Field(default_factory=dict)


class CodePlanBody(CodeFiles):
    #: Values for the files' ``variable`` declarations. Secret ones are used and not kept.
    variables: dict[str, str] = Field(default_factory=dict)


class CodeDeployBody(CodePlanBody):
    revision: str | None = None
    allow_destructive: bool = False
    note: str = Field(default="", max_length=300)


class CodeRollbackBody(BaseModel):
    allow_destructive: bool = False


class CodeAssistBody(CodeFiles):
    file: str
    line: int = 1
    ch: int = 0


class AppBody(BaseModel):
    files: dict[str, str] = Field(description="The app's .pwa files, as `{name: text}`.")
    variables: dict[str, str] = Field(default_factory=dict, description="Values for the variables the app declares. Secret ones are used once and not kept.")


def _refusal(exc: project.DeployError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"message": exc.message, "code": exc.code, **(exc.details or {})})


def register(r: Router) -> None:
    _apps(r)
    _code(r)


def _apps(r: Router) -> None:
    @r.post("/code/check", tags=["code"], request_model=AppBody, summary="What an app written in .pwa declares, the variables it needs, and its problems")
    async def check_app(ctx: HttpContext, payload: AppBody):
        """Reads the files alone, before any environment exists: what they declare, the variables they take and the environments they name."""
        require_service(ctx)
        return project.check(code_files(payload.files), payload.variables)

    @r.post("/code/install", tags=["code"], request_model=AppBody, summary="Build an app written in .pwa into this project while it is still empty")
    async def install_app_into(ctx: HttpContext, payload: AppBody):
        """An app that fails to deploy is reported with its problems; checked first, so a bad one changes nothing."""
        manage(ctx)
        n = control_of(ctx)
        files = code_files(payload.files)
        report = install.readable(files, payload.variables)
        result = await install.into_empty(n, files, payload.variables, actor=str(actor(ctx) or ""))
        details = {"name": report["project"]["name"], "version": report["project"]["version"], "counts": report["counts"]}
        await audit(ctx, "code.installed", target=report["project"]["name"], details=details)
        return created({"revealed": result["revealed"], "counts": report["counts"]})

    @r.post("/code/reload", tags=["environments"], summary="Reload the mounted Python code")
    async def reload_code(ctx: HttpContext):
        """An instance mounts no Python code, so there is nothing to load: the answer is always empty."""
        require_service(ctx)
        await audit(ctx, "code.reloaded", target="code")
        return {"modules": [], "errors": [], "router": False}


def _code(r: Router) -> None:
    base = "/code"

    @r.get(base, tags=["code"], summary="The environment written as .pwa files")
    async def pull(ctx: HttpContext):
        manage(ctx)
        n = control_of(ctx)
        try:
            return await project.pull(n, data=ctx.query_params.get("data", "").lower() in ("1", "true", "yes"))
        except project.DeployError as exc:
            raise _refusal(exc) from exc

    @r.post(f"{base}/plan", tags=["code"], request_model=CodePlanBody, summary="Check the files and list what deploying them would change")
    async def plan(ctx: HttpContext, payload: CodePlanBody):
        manage(ctx)
        n = control_of(ctx)
        try:
            return await project.plan(n, code_files(payload.files), payload.variables)
        except project.DeployError as exc:
            raise _refusal(exc) from exc

    async def run_deploy(ctx: HttpContext, files: dict[str, str], **options: Any) -> dict[str, Any]:
        try:
            result = await project.deploy(control_of(ctx), files, actor=str(actor(ctx) or ""), **options)
        except project.DeployError as exc:
            raise _refusal(exc) from exc
        await audit(ctx, "code.deployed", target="code", details={"changes": len(result["applied"])})
        return result

    @r.post(f"{base}/deploy", tags=["code"], request_model=CodeDeployBody, summary="Make the environment match the files")
    async def deploy(ctx: HttpContext, payload: CodeDeployBody):
        manage(ctx)
        return await run_deploy(
            ctx,
            code_files(payload.files),
            revision=payload.revision,
            allow_destructive=payload.allow_destructive,
            note=payload.note,
            variables=payload.variables,
        )

    @r.get(f"{base}/history", tags=["code"], summary="Recent deploys of the code")
    async def history(ctx: HttpContext):
        manage(ctx)
        return {"data": await project.history()}

    @r.post(
        f"{base}/history/{{deploy_id}}/rollback", tags=["code"], request_model=CodeRollbackBody, summary="Deploy the files as they were before a deploy"
    )
    async def rollback(ctx: HttpContext, deploy_id: str, payload: CodeRollbackBody):
        manage(ctx)
        row = await CodeDeploy.get_or_none(id=deploy_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such deploy")
        return await run_deploy(ctx, row.previous, allow_destructive=payload.allow_destructive, note=f"rollback of {deploy_id}")

    @r.post(f"{base}/assist", tags=["code"], request_model=CodeAssistBody, summary="Completions for the editor")
    async def help_editor(ctx: HttpContext, payload: CodeAssistBody):
        manage(ctx)
        n = control_of(ctx)
        api, known = PlatformApi(n), Project()

        async def rows(path: str) -> list[dict[str, Any]]:
            try:
                return rows_of(await api.call("GET", path))
            except ServiceError:
                return []  # completion is worth having without it

        for resource in await rows("resources"):
            known.add("resource", {"name": resource["name"], "fields": list(resource.get("fields") or [])})
        for held, path in ((known.flows, "flows"), (known.policies, "policies"), (known.buckets, "buckets"), (known.templates, "mail-templates")):
            held.update(row["name"] for row in await rows(path))
        for route in await rows("routes"):
            known.add("route", {k: route.get(k) for k in ("handler", "input_fields", "path")})
        name = f"{re.sub(r'[.]pwa$', '', payload.file)}.pwa"
        return {"completions": complete(code_files(payload.files), name, payload.line, payload.ch, known)}
