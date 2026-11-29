"""API versions served next to the live one: ``v1`` is always the live definitions; ``v2``, ``v3`` … are another environment's, frozen."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field
from sillo import HttpContext, Router
from sillo.exceptions import HTTPException

from pawabase_server.backup import snapshots as backups
from pawabase_server.db.models import ReleasedVersion
from pawabase_server.environments import versions as release
from pawabase_server.environments.snapshots import apply_snapshot, snapshot_environment
from pawabase_server.environments.state import bump
from pawabase_server.platform import Platform
from pawabase_server.routes.common import (
    ENV_PATTERN,
    MANAGE,
    actor,
    audit,
    get_environment,
    get_sibling,
)


class VersionCheck(BaseModel):
    #: The environment whose definitions would be released. May be this one.
    from_env: str = Field(pattern=ENV_PATTERN)


class VersionRestore(BaseModel):
    #: The version's name again, so a restore is never one stray click.
    confirm: str = Field(
        min_length=2,
        max_length=16,
        description="The name of the version being restored, typed again to confirm.",
    )


class VersionRelease(VersionCheck):
    name: str = Field(min_length=2, max_length=16)
    notes: str = Field(default="", max_length=500)


def _row(item: ReleasedVersion) -> dict[str, Any]:
    return {
        "name": item.name,
        "status": item.status,
        "live": False,
        "from_env": item.source_env,
        "notes": item.notes,
        "created_by": item.created_by,
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "retired_at": item.retired_at.isoformat() if item.retired_at else None,
        "resources": len((item.snapshot.get("definitions") or {}).get("resources", [])),
        "routes": len((item.snapshot.get("definitions") or {}).get("routes", [])),
    }


def _names(snapshot: dict[str, Any], kind: str, key: str = "name") -> set[str]:
    return {str(row.get(key)) for row in (snapshot.get("definitions") or {}).get(kind, [])}


def _route_keys(snapshot: dict[str, Any]) -> set[str]:
    rows = (snapshot.get("definitions") or {}).get("routes", [])
    return {f"{str(r.get('method', 'GET')).upper()} {r.get('path')}" for r in rows}


def _difference(live: dict[str, Any], frozen: dict[str, Any]) -> dict[str, list[str]]:
    """What the new version adds to, and leaves out of, the live definitions (names only)."""
    return {
        "resources_added": sorted(_names(frozen, "resources") - _names(live, "resources")),
        "resources_left_out": sorted(_names(live, "resources") - _names(frozen, "resources")),
        "routes_added": sorted(_route_keys(frozen) - _route_keys(live)),
        "routes_left_out": sorted(_route_keys(live) - _route_keys(frozen)),
    }


#: What is not a change worth showing: ids and when a row was written.
_IGNORED = {"id", "created_at", "updated_at", "version"}
_LABELS = {
    "resources": "Tables",
    "routes": "Routes",
    "flows": "Flows",
    "schemas": "Schemas",
    "transformers": "Transformers",
    "policies": "Policies",
    "buckets": "Buckets",
    "mail_templates": "Mail templates",
    "subscriptions": "Event subscriptions",
    "webhooks": "Webhooks",
    "inbound_hooks": "Inbound hooks",
    "schedules": "Schedules",
}


def _key(kind: str, row: dict[str, Any]) -> str:
    if kind == "routes":
        return f"{str(row.get('method') or 'GET').upper()} {row.get('path')}"
    if kind == "inbound_hooks":
        return str(row.get("slug") or row.get("name"))
    return str(row.get("name"))


def restore_diff(live: dict[str, Any], frozen: dict[str, Any]) -> list[dict[str, Any]]:
    """What restoring *frozen* over *live* does, kind by kind: what comes back (in the version, not live), what goes (live, not in the
    version), what changes and in which fields, and how much stays as it is. Only kinds with a difference are listed."""
    out = []
    for kind, label in _LABELS.items():
        now = {_key(kind, row): row for row in (live.get("definitions") or {}).get(kind, [])}
        then = {_key(kind, row): row for row in (frozen.get("definitions") or {}).get(kind, [])}
        changed = []
        for name in sorted(set(now) & set(then)):
            fields = sorted(
                k.rstrip("_")
                for k in set(now[name]) | set(then[name])
                if k not in _IGNORED and now[name].get(k) != then[name].get(k)
            )
            if fields:
                changed.append({"name": name, "fields": fields})
        added, removed = sorted(set(then) - set(now)), sorted(set(now) - set(then))
        unchanged = len(set(now) & set(then)) - len(changed)
        if added or removed or changed:
            out.append(
                {
                    "kind": kind,
                    "label": label,
                    "added": added,
                    "removed": removed,
                    "changed": changed,
                    "unchanged": unchanged,
                }
            )
    return out


def register(r: Router, platform: Platform) -> None:
    base = "/envs/{env}/versions"

    @r.get(
        base,
        auth=MANAGE,
        tags=["versions"],
        summary="The live API and every version released next to it",
    )
    async def list_versions(ctx: HttpContext, env: str):
        environment = await get_environment(env)
        rows = await ReleasedVersion.filter(environment=environment)
        live = {
            "name": "v1",
            "status": "live",
            "live": True,
            "from_env": env,
            "notes": "The live definitions.",
        }
        return {"data": [live, *[_row(item) for item in rows]]}

    @r.post(
        f"{base}/check",
        auth=MANAGE,
        tags=["versions"],
        request_model=VersionCheck,
        summary="Whether another environment's definitions can be served here as a version",
    )
    async def check_version(ctx: HttpContext, env: str, body: VersionCheck):
        environment = await get_environment(env)
        source = await get_sibling(environment, body.from_env)
        snapshot = await snapshot_environment(source)
        report = await release.check(platform, environment, snapshot)
        live = await snapshot_environment(environment)
        return {**report.view(), "difference": _difference(live, snapshot)}

    @r.post(
        base,
        auth=MANAGE,
        tags=["versions"],
        request_model=VersionRelease,
        summary="Serve another environment's definitions as /rest/<name>, over this environment's tables",
    )
    async def release_version(ctx: HttpContext, env: str, body: VersionRelease):
        if not release.NAME.match(body.name):
            raise HTTPException(
                status_code=422, detail="a version is named v2, v3 and so on; v1 is the live API"
            )
        environment = await get_environment(env)
        if await ReleasedVersion.filter(environment=environment, name=body.name).exists():
            raise HTTPException(
                status_code=409,
                detail=f"{body.name} already exists in {env}; a version name is never reused",
            )
        source = await get_sibling(environment, body.from_env)
        snapshot = await snapshot_environment(source)
        report = await release.check(platform, environment, snapshot)
        if not report.ok:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "this version cannot be served over the current tables",
                    "problems": report.problems,
                },
            )
        tables = await release.apply_additions(env, platform, environment, report, actor=actor(ctx))
        item = await ReleasedVersion.create(
            environment=environment,
            name=body.name,
            source_env=body.from_env,
            snapshot=snapshot,
            notes=body.notes,
            created_by=actor(ctx),
        )
        platform.envs.forget(env)
        await audit(
            ctx,
            "version.released",
            env=env,
            target=body.name,
            details={"from": body.from_env, "table_changes": tables},
        )
        return {**_row(item), "table_changes": tables}

    async def _version(environment: Any, name: str) -> ReleasedVersion:
        item = await ReleasedVersion.filter(environment=environment, name=name).first()
        if item is None:
            raise HTTPException(status_code=404, detail=f"no version {name!r}")
        return item

    @r.get(
        f"{base}/{{name}}/restore",
        auth=MANAGE,
        tags=["versions"],
        summary="Preview restoring a version as the live definitions: what comes back, what goes, what changes",
    )
    async def preview_restore(ctx: HttpContext, env: str, name: str):
        """Nothing changes. ``changes`` lists each kind of definition that differs; ``check`` says whether the tables allow it."""
        environment = await get_environment(env)
        item = await _version(environment, name)
        live = await snapshot_environment(environment)
        report = await release.check(platform, environment, item.snapshot)
        changes = restore_diff(live, item.snapshot)
        return {
            "version": name,
            "changes": changes,
            "identical": not changes,
            "check": report.view(),
        }

    @r.post(
        f"{base}/{{name}}/restore",
        auth=MANAGE,
        tags=["versions"],
        request_model=VersionRestore,
        summary="Make a version's definitions the live ones again (a backup of the current ones is taken first)",
    )
    async def restore_version(ctx: HttpContext, env: str, name: str, body: VersionRestore):
        """Replaces the live definitions (v1) with the version's, after storing a backup of them (``backup``) so this can be undone from
        Backups. Tables the version needs are added; nothing is dropped, and no data changes."""
        if body.confirm != name:
            raise HTTPException(
                status_code=422, detail=f"type the version's name ({name}) to confirm"
            )
        environment = await get_environment(env)
        item = await _version(environment, name)
        report = await release.check(platform, environment, item.snapshot)
        if not report.ok:
            raise HTTPException(
                status_code=409,
                detail={
                    "message": "this version cannot be restored over the current tables",
                    "problems": report.problems,
                },
            )
        changes = restore_diff(await snapshot_environment(environment), item.snapshot)
        if not changes:
            return {
                "version": name,
                "restored": False,
                "message": "the live definitions already match this version",
                "changes": [],
            }
        saved = await backups.take(
            platform,
            env,
            include=["definitions"],
            name=f"Before restoring {name}",
            note=f"The live definitions, saved before {name} was restored.",
            trigger="before-restore",
        )
        if saved.status != "complete":
            raise HTTPException(
                status_code=503,
                detail="the live definitions could not be backed up first, so nothing was restored",
            )
        tables = await release.apply_additions(env, platform, environment, report, actor=actor(ctx))
        await apply_snapshot(environment, item.snapshot)
        await bump(environment.id)
        platform.envs.forget(env)
        await audit(
            ctx,
            "version.restored",
            env=env,
            target=name,
            details={
                "backup": saved.id,
                "changes": [
                    {
                        "kind": c["kind"],
                        "added": len(c["added"]),
                        "removed": len(c["removed"]),
                        "changed": len(c["changed"]),
                    }
                    for c in changes
                ],
            },
        )
        return {
            "version": name,
            "restored": True,
            "backup": saved.id,
            "changes": changes,
            "table_changes": tables,
        }

    @r.post(
        f"{base}/{{name}}/retire", auth=MANAGE, tags=["versions"], summary="Stop serving a version"
    )
    async def retire_version(ctx: HttpContext, env: str, name: str):
        environment = await get_environment(env)
        item = await ReleasedVersion.filter(environment=environment, name=name).first()
        if item is None:
            raise HTTPException(status_code=404, detail=f"no version {name!r}")
        item.status = "retired"
        item.retired_at = datetime.now(UTC)
        await item.save(update_fields=["status", "retired_at"])
        platform.envs.forget(env)
        await audit(ctx, "version.retired", env=env, target=name)
        return _row(item)
