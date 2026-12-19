"""Environments as wholes: previews, promotion, API versions, and what this instance is and uses."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from gatekit import actor, manage, require_service
from pydantic import BaseModel, Field
from sillo import HttpContext, Router, created, no_content
from sillo.exceptions import HTTPException

from nesto.container import Nesto, nesto_of
from nesto.control.access import NAME_PATTERN, environments, open_environment, sibling
from nesto.control.code.models import CodeDeploy, CodeFile
from nesto.control.common import audit
from nesto.control.definitions import copying, tables
from nesto.control.environments import limits, previews, promote, registry, versions
from nesto.control.environments.models import Preview, ReleasedVersion
from nesto.control.services import ServiceError, services_of
from nesto.platform.fields import upsert


class PreviewCreate(BaseModel):
    name: str | None = Field(default=None, pattern=NAME_PATTERN)
    ref: str = Field(min_length=1, max_length=48, pattern=r"^[a-z0-9][a-z0-9-]*$")
    expires_in_hours: int = Field(default=72, ge=1, le=720)
    infra: dict[str, Any] = Field(default_factory=dict)
    auth: dict[str, Any] = Field(default_factory=dict)
    settings: dict[str, Any] | None = None


class PromoteRequest(BaseModel):
    to: str = Field(pattern=NAME_PATTERN)
    include: list[str] | None = Field(default=None, description="Definition kinds to copy; all when omitted")
    dry_run: bool = Field(default=False, description="Only report what would change: definitions and table changes")


class VersionCheck(BaseModel):
    #: The environment whose definitions would be released. May be this one.
    from_env: str = Field(pattern=NAME_PATTERN)


class VersionRestore(BaseModel):
    #: The version's name again, so a restore is never one stray click.
    confirm: str = Field(min_length=2, max_length=16, description="The name of the version being restored, typed again to confirm.")


class VersionRelease(VersionCheck):
    name: str = Field(min_length=2, max_length=16)
    notes: str = Field(default="", max_length=500)


class CodeFileBody(BaseModel):
    name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    description: str = ""
    source: str = ""


class CodeFilesBody(BaseModel):
    data: list[CodeFileBody]
    replace: bool = False


class CopyBody(BaseModel):
    source: str = Field(pattern=NAME_PATTERN)


def _refused(exc: copying.Refused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


async def _version(env: str, name: str) -> ReleasedVersion:
    item = await ReleasedVersion.filter(env=env, name=name).first()
    if item is None:
        raise HTTPException(status_code=404, detail=f"no version {name!r}")
    return item


async def forget(n: Nesto, env: str) -> None:
    """The environment is gone: so is what control kept for it."""
    for model in (CodeFile, CodeDeploy, ReleasedVersion, Preview):
        await model.filter(env=env).delete()


def register(r: Router) -> None:
    _runtime(r)
    _previews(r)
    _promotion(r)
    _versions(r)


def _runtime(r: Router) -> None:
    async def reached(ctx: HttpContext) -> list[dict[str, Any]]:
        context = require_service(ctx)
        return [e for e in await environments(nesto_of(ctx), env=context.env) if context.reaches(e["name"])]

    @r.get("/runtime", tags=["runtime"], summary="This runtime and its environments")
    async def runtime(ctx: HttpContext):
        n, found = nesto_of(ctx), await reached(ctx)
        settings = next(iter(found), {}).get("settings") or {}
        project = {
            "id": n.settings.project_ref,
            "name": n.settings.project_name,
            "slug": n.settings.project_ref,
            "status": "active",
            "is_default": True,
            "limits": settings.get("project_limits") or {},
        }
        return {"name": n.settings.project_name, "app_env": n.settings.app_env, "projects": [project], "environments": found}

    @r.get("/usage", tags=["runtime"], summary="Configured runtime limits and management-plane usage")
    async def usage(ctx: HttpContext):
        n, found, settings = nesto_of(ctx), await reached(ctx), nesto_of(ctx).settings
        env = ctx.query_params.get("env") or None
        keys = 0
        if env:
            await open_environment(ctx, n, env)
            answer = await services_of(n).call("GET", f"/platform/v1/envs/{env}/keys", env=env)
            now = datetime.now(UTC).isoformat()
            rows = answer.get("data") if isinstance(answer, dict) else answer
            keys = sum(1 for key in rows or [] if not key.get("revoked_at") and not (key.get("expires_at") and key["expires_at"] < now))

        def of(key: str, default: int) -> int:
            return limits.limit(env, key, default) if env else default

        return {
            "environments": {"used": len(found), "limit": settings.max_environments},
            "api_keys": {"used": keys, "limit": of("MAX_API_KEYS_PER_ENVIRONMENT", settings.max_api_keys_per_environment)},
            "uploads": {"limit": of("MAX_UPLOAD_BYTES", settings.max_upload_bytes)},
            "users": {"limit": of("MAX_USERS", settings.max_users)},
        }


def _previews(r: Router) -> None:
    @r.post("/envs/{env}/previews", tags=["previews"], request_model=PreviewCreate, summary="Create an expiring deploy-preview environment")
    async def create_preview(ctx: HttpContext, env: str, payload: PreviewCreate):
        """Clone definitions into an isolated, automatically-expiring environment."""
        n = nesto_of(ctx)
        source = await open_environment(ctx, n, env)
        known = [e["name"] for e in await environments(n, env=env)]
        await limits.require_environment_capacity(n, env, 1, used=len(known))
        name = payload.name or f"pr-{payload.ref}"
        if name in known:
            raise HTTPException(status_code=409, detail=f"environment {name!r} already exists")
        registry.check_name(name, known)
        if payload.infra:
            raise HTTPException(status_code=422, detail="infra is set by the deployment, not per environment")
        try:
            made = await previews.create(n, source, name, hours=payload.expires_in_hours, auth=payload.auth, settings=payload.settings)
        except copying.Refused as exc:
            raise _refused(exc) from exc
        details = {"source": env, "expires_at": made["preview_expires_at"], "copied": made["copied"]}
        await audit(ctx, "preview.created", env=name, target=name, details=details)
        return created(made)

    @r.delete("/envs/{env}/previews/{preview}", tags=["previews"], summary="Delete a deploy-preview environment")
    async def delete_preview(ctx: HttpContext, env: str, preview: str):
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        row = await Preview.get_or_none(env=preview)
        if row is None or row.source != env:
            raise HTTPException(status_code=404, detail="no such deploy preview")
        await previews.remove(n, row)
        await forget(n, preview)
        await audit(ctx, "preview.deleted", env=preview, target=preview)
        return no_content()


def _promotion(r: Router) -> None:
    @r.post(
        "/envs/{env}/promote",
        tags=["environments"],
        request_model=PromoteRequest,
        summary="Copy definitions to another environment, and add what its tables need",
    )
    async def promote_environment(ctx: HttpContext, env: str, payload: PromoteRequest):
        n, target = nesto_of(ctx), payload.to
        await open_environment(ctx, n, env)
        await sibling(ctx, n, target)
        found = await promote.review(n, env, target, payload.include)
        if payload.dry_run:
            return {"from": env, "to": target, "dry_run": True, "definitions": found.definitions, "tables": found.tables, "blocked": found.blocked}
        if found.blocked:
            raise HTTPException(status_code=409, detail={"message": "a table change cannot be made as things stand", "problems": found.blocked})
        try:
            copied, changed = await promote.run(n, env, target, found, actor=actor(ctx))
        except copying.Refused as exc:
            raise _refused(exc) from exc
        details = {"from": env, "copied": copied}
        await n.events.emit(target, "environment.promoted", details, actor=actor(ctx), subject=target)
        await audit(ctx, "environment.promoted", env=target, target=target, details=details)
        needs_review = [table for table in found.tables if table["needs_review"]]
        return {"from": env, "to": target, "copied": copied, "tables_changed": changed, "needs_review": needs_review}


def _versions(r: Router) -> None:
    base = "/envs/{env}/versions"

    async def announce(ctx: HttpContext, env: str, action: str, name: str, details: dict[str, Any] | None = None) -> None:
        n = nesto_of(ctx)
        await n.events.emit(env, f"version.{action}", {"name": name, **(details or {})}, actor=actor(ctx), subject=name)
        await audit(ctx, f"version.{action}", env=env, target=name, details=details)

    @r.get(base, tags=["versions"], summary="The live API and every version released next to it")
    async def list_versions(ctx: HttpContext, env: str):
        await open_environment(ctx, nesto_of(ctx), env)
        live = {"name": "v1", "status": "live", "live": True, "from_env": env, "notes": "The live definitions."}
        return {"data": [live, *[versions.view(item) for item in await ReleasedVersion.filter(env=env)]]}

    @r.post(
        f"{base}/check", tags=["versions"], request_model=VersionCheck, summary="Whether another environment's definitions can be served here as a version"
    )
    async def check_version(ctx: HttpContext, env: str, payload: VersionCheck):
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        await sibling(ctx, n, payload.from_env)
        wanted = await versions.definitions_of(n, payload.from_env)
        report = await tables.check(n, env, wanted)
        return {**report.view(), "difference": versions.names_changed(await versions.definitions_of(n, env), wanted)}

    @r.post(
        base,
        tags=["versions"],
        request_model=VersionRelease,
        summary="Serve another environment's definitions as /rest/<name>, over this environment's tables",
    )
    async def release_version(ctx: HttpContext, env: str, payload: VersionRelease):
        if not versions.NAME.match(payload.name):
            raise HTTPException(status_code=422, detail="a version is named v2, v3 and so on; v1 is the live API")
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        if await ReleasedVersion.filter(env=env, name=payload.name).exists():
            raise HTTPException(status_code=409, detail=f"{payload.name} already exists in {env}; a version name is never reused")
        await sibling(ctx, n, payload.from_env)
        snapshot = await versions.freeze(n, payload.from_env)
        report = await tables.check(n, env, snapshot["definitions"])
        if not report.ok:
            raise HTTPException(
                status_code=409, detail={"message": "this version cannot be served over the current tables", "problems": report.problems}
            )
        ran = await tables.apply_additions(n, env, report, actor=actor(ctx))
        item = await ReleasedVersion.create(
            env=env, name=payload.name, source_env=payload.from_env, snapshot=snapshot, notes=payload.notes, created_by=actor(ctx)
        )
        await announce(ctx, env, "released", payload.name, {"from": payload.from_env, "table_changes": ran})
        return {**versions.view(item), "table_changes": ran}

    @r.get(
        f"{base}/{{name}}/restore",
        tags=["versions"],
        summary="Preview restoring a version as the live definitions: what comes back, what goes, what changes",
    )
    async def preview_restore(ctx: HttpContext, env: str, name: str):
        """Nothing changes. ``changes`` lists each kind of definition that differs; ``check`` says whether the tables allow it."""
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        frozen = (await _version(env, name)).snapshot["definitions"]
        report = await tables.check(n, env, frozen)
        changes = versions.restore_diff(await versions.definitions_of(n, env), frozen)
        return {"version": name, "changes": changes, "identical": not changes, "check": report.view()}

    @r.post(
        f"{base}/{{name}}/restore",
        tags=["versions"],
        request_model=VersionRestore,
        summary="Make a version's definitions the live ones again (a backup of the current ones is taken first)",
    )
    async def restore_version(ctx: HttpContext, env: str, name: str, payload: VersionRestore):
        """Replaces the live definitions (v1) with the version's, after storing a backup of them (``backup``) so this can be undone from
        Backups. Tables the version needs are added; nothing is dropped, and no data changes."""
        if payload.confirm != name:
            raise HTTPException(status_code=422, detail=f"type the version's name ({name}) to confirm")
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        snapshot = (await _version(env, name)).snapshot
        report = await tables.check(n, env, snapshot["definitions"])
        if not report.ok:
            raise HTTPException(
                status_code=409, detail={"message": "this version cannot be restored over the current tables", "problems": report.problems}
            )
        changes = versions.restore_diff(await versions.definitions_of(n, env), snapshot["definitions"])
        if not changes:
            return {"version": name, "restored": False, "message": "the live definitions already match this version", "changes": []}
        backup = await _back_up(n, env, name)
        ran = await tables.apply_additions(n, env, report, actor=actor(ctx))
        try:
            await versions.restore(n, env, snapshot)
        except copying.Refused as exc:
            raise HTTPException(status_code=exc.status, detail=f"{exc}. The definitions as they were are in the backup {backup}") from exc
        summary = [{"kind": c["kind"], **{k: len(c[k]) for k in ("added", "removed", "changed")}} for c in changes]
        await announce(ctx, env, "restored", name, {"backup": backup, "changes": summary})
        return {"version": name, "restored": True, "backup": backup, "changes": changes, "table_changes": ran}

    @r.post(f"{base}/{{name}}/retire", tags=["versions"], summary="Stop serving a version")
    async def retire_version(ctx: HttpContext, env: str, name: str):
        await open_environment(ctx, nesto_of(ctx), env)
        item = await _version(env, name)
        item.status = "retired"
        item.retired_at = datetime.now(UTC)
        await item.save(update_fields=["status", "retired_at"])
        await announce(ctx, env, "retired", name)
        return versions.view(item)


async def _back_up(n: Nesto, env: str, name: str) -> str:
    """A backup of the live definitions. Without a whole one nothing is restored."""
    body = {"include": ["definitions"], "name": f"Before restoring {name}", "note": f"The live definitions, saved before {name} was restored."}
    try:
        saved = await services_of(n).call("POST", f"/platform/v1/envs/{env}/snapshots", env=env, json=body)
    except ServiceError as exc:
        saved = {"status": f"failed: {exc}"}
    if saved.get("status") != "complete":
        raise HTTPException(status_code=503, detail="the live definitions could not be backed up first, so nothing was restored")
    return saved["id"]


def register_internal(r: Router) -> None:
    """What the other services ask control, with their secret keys."""

    @r.get("/versions/{name}", summary="A released version's definitions, to serve")
    async def version(ctx: HttpContext, name: str):
        env = ctx.query_params.get("env") or require_service(ctx).env
        manage(ctx, env)
        return versions.served(await _version(env, name))

    @r.get("/code-files", summary="The stored .pwa files, for a backup")
    async def code_files(ctx: HttpContext):
        env = ctx.query_params.get("env") or require_service(ctx).env
        manage(ctx, env)
        rows = await CodeFile.filter(env=env)
        return {"data": [{"name": row.name, "description": row.description, "source": row.source} for row in rows]}

    @r.put("/code-files", request_model=CodeFilesBody, summary="Put stored .pwa files back")
    async def put_code_files(ctx: HttpContext, payload: CodeFilesBody):
        env = ctx.query_params.get("env") or require_service(ctx).env
        manage(ctx, env)
        for file in payload.data:
            await upsert(CodeFile, {"description": file.description, "source": file.source}, env=env, name=file.name)
        if payload.replace:
            await CodeFile.filter(env=env).exclude(name__in=[f.name for f in payload.data]).delete()
        return {"files": len(payload.data)}

    @r.post("/environments/{env}/copy", request_model=CopyBody, summary="Fill a new environment with another's definitions and empty tables")
    async def copy(ctx: HttpContext, env: str, payload: CopyBody):
        n = nesto_of(ctx)
        await open_environment(ctx, n, env)
        await sibling(ctx, n, payload.source)
        try:
            return {"copied": await copying.copy_environment(n, payload.source, env)}
        except copying.Refused as exc:
            raise _refused(exc) from exc
