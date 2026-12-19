"""Reading and changing the instance's project: its name, owner, plan limits, and the pause every environment can be put in."""

from __future__ import annotations

import logging
import re
from typing import Any

from tortoise.exceptions import IntegrityError

from tendo.container import Tendo
from tendo.instance.models import Project
from tendo.platform.errors import AgentError
from tendo.platform.services import ServiceError

logger = logging.getLogger("tendo.project")

NAME = re.compile(r"^[a-z][a-z0-9-]{0,62}$")
LIMITS = "project_limits"
#: What a paused project's environments answer.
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
    """The project with its name and limits as the registry has them now, or as last read when kessi does not answer."""
    project = await row(t)
    try:
        environments = await t.services.environments()
    except ServiceError as exc:
        logger.warning("could not read the registry; using what was last known: %s", exc)
        return project
    if environments:
        main = next((e for e in environments if e.get("is_default")), environments[0])
        name = main.get("project_name") or project.name
        limits = (main.get("settings") or {}).get(LIMITS) or {}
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
    project = await current(t)
    environments = await t.services.environments()
    return {**view(project), "environments": [{"name": e["name"], "slug": e["name"], "is_default": e.get("is_default", False)} for e in environments]}


async def update(t: Tendo, *, name: str | None = None, limits: dict[str, Any] | None = None, owner: dict[str, Any] | None = None) -> dict[str, Any]:
    """Rename the project or change its limits (in every environment of the registry, which all services read), or record its owner."""
    project = await row(t)
    if name is not None or limits is not None:
        for environment in await t.services.environments():
            changes: dict[str, Any] = {}
            if name is not None:
                changes["project_name"] = name
            if limits is not None:
                changes["settings"] = {**(environment.get("settings") or {}), LIMITS: limits}
            await t.services.update_environment(environment["name"], **changes)
    if name is not None:
        project.name = name[:120]
    if limits is not None:
        project.limits = limits
    if owner is not None:
        project.details = {**(project.details or {}), "owner": {key: str(owner.get(key) or "")[:120] for key in ("ref", "slug", "name")}}
    await project.save()
    return view(project)


async def create_environment(t: Tendo, name: str, *, keys: bool) -> dict[str, Any]:
    """Make an environment under the project's limits. One that exists already is answered without keys, so asking again is safe."""
    if not NAME.fullmatch(name):
        raise AgentError("an environment name is lowercase letters, digits and dashes, starting with a letter")
    project = await current(t)
    settings = {LIMITS: project.limits} if project.limits else {}
    try:
        made = await t.services.call(
            "kessi", "POST", "/platform/v1/envs",
            json={"name": name, "project_name": project.name, "settings": settings, "default_keys": keys},
        )  # fmt: skip
    except ServiceError as exc:
        if exc.status != 409:
            raise
        found = await t.services.environment(name)
        return {"name": found["name"], "slug": found["name"], "created": False, "keys": {}}
    return {"name": made["name"], "slug": made["name"], "created": True, "keys": made.get("keys") or {}}


async def status(t: Tendo, *, database: dict[str, Any]) -> dict[str, Any]:
    environments = await t.services.environments()
    archived = bool(((await row(t)).details or {}).get("archive"))
    return {"ready": bool(database.get("ok")) and bool(environments) and not archived, "database": database, "environments": [e["name"] for e in environments]}


# ── the pause ───────────────────────────────────────────────────────────


async def pause(t: Tendo) -> dict[str, Any]:
    """Put every environment in the paused state. Answers what each had before, for :func:`put_back`."""
    kept: dict[str, Any] = {}
    for environment in await t.services.environments():
        settings = dict(environment.get("settings") or {})
        kept[environment["name"]] = settings.get("maintenance")
        await t.services.update_environment(environment["name"], settings={**settings, "maintenance": PAUSED})
    return kept


async def put_back(t: Tendo, kept: dict[str, Any]) -> None:
    """Lift the pause, leaving any other maintenance as it was before it."""
    for environment in await t.services.environments():
        settings = dict(environment.get("settings") or {})
        if not (settings.get("maintenance") or {}).get("paused"):
            continue
        settings.pop("maintenance")
        if kept.get(environment["name"]):
            settings["maintenance"] = kept[environment["name"]]
        await t.services.update_environment(environment["name"], settings=settings)
