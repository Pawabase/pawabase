"""What this instance is and uses (``/runtime``, ``/usage``), and what the other services ask control for (the stored ``.pwa`` files)."""

from __future__ import annotations

from datetime import UTC, datetime

from gatekit import manage
from pydantic import BaseModel, Field
from sillo import HttpContext, Router

from control.container import control_of
from control.control.access import settings_of
from control.control.code.models import CodeFile
from control.control.environments import limits
from control.control.services import services_of
from control.platform.fields import upsert


class CodeFileBody(BaseModel):
    name: str
    description: str = ""
    source: str = ""


class CodeFilesBody(BaseModel):
    data: list[CodeFileBody] = Field(default_factory=list)
    replace: bool = False


def register(r: Router) -> None:
    @r.get("/runtime", tags=["runtime"], summary="This runtime and its project")
    async def runtime(ctx: HttpContext):
        manage(ctx)
        n = control_of(ctx)
        settings = await settings_of(n)
        project = {
            "id": n.settings.project_ref,
            "name": n.settings.project_name,
            "slug": n.settings.project_ref,
            "status": "active",
            "limits": settings.get("project_limits") or {},
        }
        return {"name": n.settings.project_name, "app_env": n.settings.app_env, "project": project}

    @r.get("/usage", tags=["runtime"], summary="Configured runtime limits and management-plane usage")
    async def usage(ctx: HttpContext):
        manage(ctx)
        n = control_of(ctx)
        settings = n.settings
        answer = await services_of(n).call("GET", "/platform/v1/keys")
        now = datetime.now(UTC).isoformat()
        rows = answer.get("data") if isinstance(answer, dict) else answer
        keys = sum(1 for key in rows or [] if not key.get("revoked_at") and not (key.get("expires_at") and key["expires_at"] < now))
        return {
            "api_keys": {"used": keys, "limit": limits.limit("MAX_API_KEYS", settings.max_api_keys)},
            "uploads": {"limit": limits.limit("MAX_UPLOAD_BYTES", settings.max_upload_bytes)},
            "users": {"limit": limits.limit("MAX_USERS", settings.max_users)},
        }


def register_internal(r: Router) -> None:
    """What the other services ask control, with their secret keys."""

    @r.get("/code-files", summary="The stored .pwa files, for a backup")
    async def code_files(ctx: HttpContext):
        manage(ctx)
        rows = await CodeFile.all()
        return {"data": [{"name": row.name, "description": row.description, "source": row.source} for row in rows]}

    @r.put("/code-files", request_model=CodeFilesBody, summary="Put stored .pwa files back")
    async def put_code_files(ctx: HttpContext, payload: CodeFilesBody):
        manage(ctx)
        for file in payload.data:
            await upsert(CodeFile, {"description": file.description, "source": file.source}, name=file.name)
        if payload.replace:
            await CodeFile.exclude(name__in=[f.name for f in payload.data]).delete()
        return {"files": len(payload.data)}
