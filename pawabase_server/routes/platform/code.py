"""The environment as ``.pwa`` code: read it, see what deploying changes, deploy it, undo it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from pawabase_server.db.models import CodeDeploy
from pawabase_server.pwa import project
from pawabase_server.pwa.assist import Project, complete
from pawabase_server.routes.common import MANAGE, actor, audit, get_environment

if TYPE_CHECKING:
    from pawabase_server.platform import Platform

MAX_SOURCE = 20_000_000


class CodeFiles(BaseModel):
    files: dict[str, str] = Field(default_factory=dict)


class CodeDeployBody(CodeFiles):
    revision: str | None = None
    allow_destructive: bool = False
    note: str = Field(default="", max_length=300)


class CodeRollbackBody(BaseModel):
    allow_destructive: bool = False


class CodeAssistBody(CodeFiles):
    file: str
    line: int = 1
    ch: int = 0


def _files(files: dict[str, str]) -> dict[str, str]:
    if sum(len(text) for text in files.values()) > MAX_SOURCE:
        raise HTTPException(status_code=413, detail="the code is too large")
    out = {}
    for name, text in files.items():
        stem = name.removesuffix(".pwa")
        if not stem or not stem.replace("_", "").replace("-", "").isalnum() or len(stem) > 64:
            raise HTTPException(
                status_code=422, detail=f"{name!r} isn't a file name: letters, digits, - and _ only"
            )
        out[f"{stem}.pwa"] = text
    return out


def _refusal(exc: Exception) -> HTTPException:
    detail = {"message": exc.message, "code": exc.code, **(getattr(exc, "details", None) or {})}
    return HTTPException(status_code=exc.status, detail=detail)


def register(r: Router, platform: Platform) -> None:
    base = "/envs/{env}/code"

    @r.get(base, auth=MANAGE, tags=["code"], summary="The environment written as .pwa files")
    async def pull(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        try:
            return await project.pull(platform, environment)
        except project.DeployError as exc:
            raise _refusal(exc) from exc

    @r.post(
        f"{base}/plan",
        auth=MANAGE,
        tags=["code"],
        request_model=CodeFiles,
        summary="Check the files and list what deploying them would change",
    )
    async def plan(ctx: HttpContext, env: str, body: CodeFiles):
        environment = await get_environment(env)
        try:
            return await project.plan(platform, environment, _files(body.files))
        except project.DeployError as exc:
            raise _refusal(exc) from exc

    async def run_deploy(
        ctx: HttpContext,
        env: str,
        files: dict[str, str],
        *,
        revision: str | None,
        allow: bool,
        note: str,
    ):
        environment = await get_environment(env)
        try:
            result = await project.deploy(
                platform,
                environment,
                files,
                revision=revision,
                allow_destructive=allow,
                actor=str(actor(ctx) or ""),
                note=note,
            )
        except project.DeployError as exc:
            raise _refusal(exc) from exc
        await audit(
            ctx, "code.deployed", env=env, target=env, details={"changes": len(result["applied"])}
        )
        return result

    @r.post(
        f"{base}/deploy",
        auth=MANAGE,
        tags=["code"],
        request_model=CodeDeployBody,
        summary="Make the environment match the files",
    )
    async def deploy(ctx: HttpContext, env: str, body: CodeDeployBody):
        return await run_deploy(
            ctx,
            env,
            _files(body.files),
            revision=body.revision,
            allow=body.allow_destructive,
            note=body.note,
        )

    @r.get(f"{base}/history", auth=MANAGE, tags=["code"], summary="Recent deploys of the code")
    async def history(ctx: HttpContext, env: str):
        return {"data": await project.history(await get_environment(env))}

    @r.post(
        f"{base}/history/{{deploy_id}}/rollback",
        auth=MANAGE,
        tags=["code"],
        request_model=CodeRollbackBody,
        summary="Deploy the files as they were before a deploy",
    )
    async def rollback(ctx: HttpContext, env: str, deploy_id: str, body: CodeRollbackBody):
        environment = await get_environment(env)
        row = await CodeDeploy.get_or_none(environment=environment, id=deploy_id)
        if row is None:
            raise HTTPException(status_code=404, detail="no such deploy")
        return await run_deploy(
            ctx,
            env,
            row.previous,
            revision=None,
            allow=body.allow_destructive,
            note=f"rollback of {deploy_id}",
        )

    @r.post(
        f"{base}/assist",
        auth=MANAGE,
        tags=["code"],
        request_model=CodeAssistBody,
        summary="Completions for the editor",
    )
    async def help_editor(ctx: HttpContext, env: str, body: CodeAssistBody):
        environment = await get_environment(env)
        state = await platform.state(environment.name)
        known = Project()
        for name, resource in state.resources.items():
            known.add("resource", {"name": name, "fields": list(resource.fields_ or [])})
        known.flows.update(state.flows)
        known.policies.update(state.policies)
        known.buckets.update(state.buckets)
        known.templates.update(state.mail_templates)
        for route in state.routes:
            known.add(
                "route",
                {"handler": route.handler, "input_fields": route.input_fields, "path": route.path},
            )
        files = _files(body.files)
        return {
            "completions": complete(
                files, f"{body.file.removesuffix('.pwa')}.pwa", body.line, body.ch, known
            )
        }
