"""The environment as ``.pwa`` code: read it, see what deploying changes, deploy it, undo it, or build a whole app from it."""

from __future__ import annotations

import re
from typing import Any

from gatekit import actor, require_service
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created
from sillo.exceptions import HTTPException

from nesto.container import nesto_of
from nesto.control.access import manage_instance, open_environment
from nesto.control.code import install, project
from nesto.control.code.assist import Project, complete
from nesto.control.code.files import code_files
from nesto.control.code.models import CodeDeploy
from nesto.control.common import audit
from nesto.control.definitions.client import PlatformApi, rows_of
from nesto.control.services import ServiceError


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


class AppInstallBody(AppBody):
    environments: list[str] | None = Field(
        default=None, min_length=1, max_length=10, description="The new environments to build. Left out, the ones the app names."
    )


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

    @r.post("/code/install", tags=["code"], request_model=AppInstallBody, summary="Build new environments from an app written in .pwa")
    async def install_app(ctx: HttpContext, payload: AppInstallBody):
        """Creates each environment and deploys the app into it. Every environment must be new; if one fails, all are removed. Sample rows
        (`seed`) go into the first environment only."""
        n = nesto_of(ctx)
        context = await manage_instance(ctx, n)
        files = code_files(payload.files)
        report = install.readable(files, payload.variables)
        names = list(dict.fromkeys(payload.environments or report["project"]["environments"] or install.DEFAULT_ENVIRONMENTS))
        made = await install.into_new(n, files, payload.variables, names, env=context.env, actor=str(actor(ctx) or ""))
        details = {"name": report["project"]["name"], "counts": report["counts"]}
        await audit(ctx, "code.installed", target=", ".join(names), details=details)
        return created({"environments": names, "keys": made["keys"], "revealed": made["revealed"], "counts": report["counts"]})

    @r.post("/envs/{env}/code/install", tags=["code"], request_model=AppBody, summary="Build an app written in .pwa into an environment that is still empty")
    async def install_app_into(ctx: HttpContext, env: str, payload: AppBody):
        """The app is first rehearsed in a scratch environment, so one that fails leaves this environment as it was."""
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        files = code_files(payload.files)
        report = install.readable(files, payload.variables)
        result = await install.into_empty(n, env, files, payload.variables, actor=str(actor(ctx) or ""))
        details = {"name": report["project"]["name"], "version": report["project"]["version"], "counts": report["counts"]}
        await audit(ctx, "code.installed", env=env, target=env, details=details)
        return created({"environment": env, "revealed": result["revealed"], "counts": report["counts"]})

    @r.post("/code/reload", tags=["environments"], summary="Reload the mounted Python code")
    async def reload_code(ctx: HttpContext):
        """An instance mounts no Python code, so there is nothing to load: the answer is always empty."""
        require_service(ctx)
        await audit(ctx, "code.reloaded", target="code")
        return {"modules": [], "errors": [], "router": False}


def _code(r: Router) -> None:
    base = "/envs/{env}/code"

    @r.get(base, tags=["code"], summary="The environment written as .pwa files")
    async def pull(ctx: HttpContext, env: str):
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        try:
            return await project.pull(n, env, data=ctx.query_params.get("data", "").lower() in ("1", "true", "yes"))
        except project.DeployError as exc:
            raise _refusal(exc) from exc

    @r.post(f"{base}/plan", tags=["code"], request_model=CodePlanBody, summary="Check the files and list what deploying them would change")
    async def plan(ctx: HttpContext, env: str, payload: CodePlanBody):
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        try:
            return await project.plan(n, env, code_files(payload.files), payload.variables)
        except project.DeployError as exc:
            raise _refusal(exc) from exc

    async def run_deploy(ctx: HttpContext, env: str, files: dict[str, str], **options: Any) -> dict[str, Any]:
        try:
            result = await project.deploy(nesto_of(ctx), env, files, actor=str(actor(ctx) or ""), **options)
        except project.DeployError as exc:
            raise _refusal(exc) from exc
        await audit(ctx, "code.deployed", env=env, target=env, details={"changes": len(result["applied"])})
        return result

    @r.post(f"{base}/deploy", tags=["code"], request_model=CodeDeployBody, summary="Make the environment match the files")
    async def deploy(ctx: HttpContext, env: str, payload: CodeDeployBody):
        await open_environment(ctx, nesto_of(ctx), env)
        return await run_deploy(
            ctx,
            env,
            code_files(payload.files),
            revision=payload.revision,
            allow_destructive=payload.allow_destructive,
            note=payload.note,
            variables=payload.variables,
        )

    @r.get(f"{base}/history", tags=["code"], summary="Recent deploys of the code")
    async def history(ctx: HttpContext, env: str):
        await open_environment(ctx, nesto_of(ctx), env)
        return {"data": await project.history(env)}

    @r.post(
        f"{base}/history/{{deploy_id}}/rollback", tags=["code"], request_model=CodeRollbackBody, summary="Deploy the files as they were before a deploy"
    )
    async def rollback(ctx: HttpContext, env: str, deploy_id: str, payload: CodeRollbackBody):
        await open_environment(ctx, nesto_of(ctx), env)
        row = await CodeDeploy.get_or_none(env=env, id=deploy_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such deploy")
        return await run_deploy(ctx, env, row.previous, allow_destructive=payload.allow_destructive, note=f"rollback of {deploy_id}")

    @r.post(f"{base}/assist", tags=["code"], request_model=CodeAssistBody, summary="Completions for the editor")
    async def help_editor(ctx: HttpContext, env: str, payload: CodeAssistBody):
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        api, known = PlatformApi(n, env), Project()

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
