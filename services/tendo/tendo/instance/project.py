"""Reading and changing the instance's project: its name, owner, plan limits, and the pause it can be put in."""

from __future__ import annotations

import logging
from typing import Any

from tortoise.exceptions import IntegrityError

from tendo.container import Tendo
from tendo.instance.models import Project
from tendo.platform.errors import AgentError
from tendo.platform.services import ServiceError

logger = logging.getLogger("tendo.project")

LIMITS = "project_limits"
#: What a paused project answers.
PAUSED = {
    "enabled": True,
    "message": "This project is paused. Its owner can restart it from the Pawabase dashboard.",
    "retry_after": 3600,
    "allow_secret_keys": False,
    "paused": True,
}


async def row(t: Tendo) -> Project:
    """The project's row alone, without asking the registry."""
    ref = t.settings.project_ref
    project = await Project.get_or_none(id=ref)
    if project is None:
        try:
            project = await Project.create(id=ref, name=ref, slug=ref[:63])
        except IntegrityError:
            project = await Project.get(id=ref)
    return project


async def current(t: Tendo) -> Project:
    """The project with its name and limits as kessi has them now, or as last read when kessi does not answer."""
    project = await row(t)
    try:
        found = await t.services.project()
    except ServiceError as exc:
        logger.warning("could not read kessi; using what was last known: %s", exc)
        return project
    name = found.get("project_name") or project.name
    limits = (found.get("settings") or {}).get(LIMITS) or {}
    if (name, limits) != (project.name, project.limits):
        project.name, project.limits = name[:120], limits
        await project.save(update_fields=["name", "limits"])
    return project


def check_ref(t: Tendo, ref: str | None) -> None:
    if ref != t.settings.project_ref:
        raise AgentError(f"no project {ref!r}", status=404, code="not_found")


def owner_of(project: Project) -> dict[str, str]:
    """The organisation the control plane says owns the project (empty values when it never said)."""
    owner = (project.details or {}).get("owner") or {}
    return {key: str(owner.get(key) or "") for key in ("ref", "slug", "name")}


def view(project: Project) -> dict[str, Any]:
    details = project.details or {}
    return {
        "id": project.id,
        "name": project.name,
        "slug": project.slug,
        "status": "paused" if details.get("archive") else "ready",
        "limits": project.limits or {},
        "owner": details.get("owner") or None,
        "archive": details.get("archive") or None,
        "created_at": project.created_at.isoformat() if project.created_at else None,
    }


async def show(t: Tendo) -> dict[str, Any]:
    return view(await current(t))


async def update(t: Tendo, *, name: str | None = None, limits: dict[str, Any] | None = None, owner: dict[str, Any] | None = None) -> dict[str, Any]:
    """Rename the project or change its limits (kessi publishes both to the other services), or record its owner."""
    project = await row(t)
    if name is not None or limits is not None:
        changes: dict[str, Any] = {}
        if name is not None:
            changes["project_name"] = name
        if limits is not None:
            changes["settings"] = {**((await t.services.project()).get("settings") or {}), LIMITS: limits}
        await t.services.update_project(**changes)
    if name is not None:
        project.name = name[:120]
    if limits is not None:
        project.limits = limits
    if owner is not None:
        project.details = {**(project.details or {}), "owner": {key: str(owner.get(key) or "")[:120] for key in ("ref", "slug", "name")}}
    await project.save()
    return view(project)


async def status(t: Tendo, *, database: dict[str, Any]) -> dict[str, Any]:
    archived = bool(((await row(t)).details or {}).get("archive"))
    return {"ready": bool(database.get("ok")) and not archived, "database": database}


# ── the pause ───────────────────────────────────────────────────────────


async def pause(t: Tendo) -> Any:
    """Put the project in the paused state. Answers what maintenance it had before, for :func:`put_back`."""
    settings = dict((await t.services.project()).get("settings") or {})
    kept = settings.get("maintenance")
    await t.services.update_project(settings={**settings, "maintenance": PAUSED})
    return kept


async def put_back(t: Tendo, kept: Any) -> None:
    """Lift the pause, leaving any other maintenance as it was before it."""
    settings = dict((await t.services.project()).get("settings") or {})
    if not (settings.get("maintenance") or {}).get("paused"):
        return
    settings.pop("maintenance")
    if kept:
        settings["maintenance"] = kept
    await t.services.update_project(settings=settings)
