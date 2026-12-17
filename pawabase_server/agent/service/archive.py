"""Archive a quiet project: keep its data in the central bucket, drop its database, and bring it back when its owner resumes.

Cloud pauses a project that has had no traffic for days (``Cloud: services/hibernation``). Archiving takes a whole sealed ``pg_dump``,
reads it back, pins it, and only then unbinds the database; resuming restores that dump into a new empty database and binds it. The
dump is the only copy of the project's data while it is archived, so every step before the unbinding can fail without losing anything.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from typing import Any

from pawabase_server.agent.service.move import (
    SETTLE_SECONDS,
    MoveError,
    _counts,
    _moving,
    _pause,
    _set_maintenance,
    unpause,
)
from pawabase_server.backup import central
from pawabase_server.data.source import DataSourceError
from pawabase_server.db import platform_move
from pawabase_server.db.models import Project, ProjectDatabaseBinding, ProjectPlatform
from pawabase_server.projects import refs
from pawabase_server.projects.manager import ProjectError, ProjectManager
from pawabase_server.settings import Settings

logger = logging.getLogger("pawabase.agent.archive")



async def archive_database(
    manager: ProjectManager,
    settings: Settings,
    drop,
    names: dict[str, str],
    ref: str,
    *,
    check: bool = False,
    settle: int = SETTLE_SECONDS,
) -> dict[str, Any]:
    """Keep the project's data in the central bucket and unbind its database, pausing the project until :func:`resume_database`.

    In order: every environment is put in the paused state and the gateways are given time to see it; the project's platform data
    (environments, users, keys), if it lives in its own database, moves back to the installation's, so a paused project still answers
    "paused"; a whole ``pg_dump`` is taken, sealed, stored and **read back**; the copy is pinned (retention never removes it); only then
    is the database unbound (and dropped when this plane made it; an outside database, such as a Pxxl one, is its owner's to remove: the
    caller does that once this has answered).

    Any failure before the unbinding lifts the pause and leaves the project on its database as it was: nothing is lost, and it can be tried
    again. *check* only reports whether the project could be archived and how big its database is.
    """
    project = await manager.find(ref)
    if project.is_default:
        raise ProjectError("the default project is never archived", "protected")
    if not central.enabled(settings):
        raise ProjectError("central backups are off on this plane, so there is nowhere to keep the data", "backups_off")
    binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
    if binding is None:
        raise ProjectError("the project has no database to archive", "not_bound")
    if (project.details or {}).get("archive"):
        raise ProjectError("the project is archived already", "archived")
    address = refs.resolve_ref(manager.box, binding.connection_ref)
    if check:
        counts = await _counts(address)
        return {"archivable": True, "tables": len(counts), "rows": sum(counts.values()), "managed": binding.mode == "managed"}
    if project.id in _moving:
        raise ProjectError("the project is being moved already", "busy")
    _moving.add(project.id)
    kept = await _set_maintenance(project.id, True, {})
    paused = False
    try:
        await manager._invalidate(project)  # noqa: SLF001
        await asyncio.sleep(settle)
        if await ProjectPlatform.filter(project_id=project.id, status="ready").exists():
            await platform_move.move_out(project.id)
        record = await central.take(
            settings, project, trigger="pause", note="Paused for inactivity", manager=manager, actor="archive", pin=True
        )
        if record.status != "complete":
            raise MoveError(f"the copy could not be made, so nothing was changed: {record.error}", "backup_failed")
        read_back = await central.verify(settings, record, actor="archive")
        if not read_back["ok"]:
            raise MoveError(f"the copy does not read back, so nothing was changed: {read_back['detail']}", "verify_failed")
        await _pause(project)
        paused = True
        await ProjectDatabaseBinding.filter(project_id=project.id).delete()
        if binding.mode == "managed":
            await drop(role=names["role"], database=names["database"])
        project.details = {
            **(project.details or {}),
            "database": "external",  # its next database is its own, made when it resumes
            "archive": {
                "backup_id": record.id,
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "bytes": record.dump_bytes,
                "was": binding.mode,
            },
        }
        await project.save()
    except (MoveError, ProjectError, DataSourceError, OSError, central.BackupError) as error:
        logger.error("archiving %s failed: %s", project.id, error)
        raise ProjectError(f"the project stays as it was: {error}", getattr(error, "code", "archive_failed")) from error
    finally:
        _moving.discard(project.id)
        # Nothing was unbound by this call: lift the maintenance it put on. Unless another call archived the project meanwhile
        # (two requests at once): then the pause that one left is the right state, and putting back what this one saw would hide it.
        if not paused and not await _archived(project.id):
            await _set_maintenance(project.id, False, kept)
        await manager._invalidate(project)  # noqa: SLF001
    logger.info("archived %s into %s (%d bytes)", project.id, record.id, record.dump_bytes)
    return {"archived": True, "backup_id": record.id, "bytes": record.dump_bytes, "tables": len(record.counts or {}), "was": binding.mode}


async def _archived(project_id: str) -> bool:
    fresh = await Project.get_or_none(id=project_id)
    return bool(fresh is not None and (fresh.details or {}).get("archive"))


async def resume_database(
    manager: ProjectManager, settings: Settings, ref: str, url: str, *, backup_id: str | None = None
) -> dict[str, Any]:
    """Put an archived project's data into *url* (a new, empty database the caller made), bind the project to it and lift the pause.

    Every table the copy held must be there afterwards, or the project stays archived (the database can be emptied and the call repeated:
    the restore cleans before it writes). The copy in the bucket is kept either way."""
    project = await manager.find(ref)
    archive = (project.details or {}).get("archive") or {}
    wanted = backup_id or archive.get("backup_id")
    if not wanted:
        raise ProjectError("the project is not archived", "not_archived")
    if await ProjectDatabaseBinding.filter(project_id=project.id).exists():
        raise ProjectError("the project has a database already", "already_bound")
    if project.id in _moving:
        raise ProjectError("the project is being moved already", "busy")
    problem = await manager.probe(url)
    if problem:
        raise ProjectError(f"the new database cannot be used: {problem}", "unreachable")
    _moving.add(project.id)
    started = time.monotonic()
    try:
        record = await central.find(wanted)
        if record.status != "complete":
            raise MoveError(f"backup {record.id} is {record.status}, not complete", "backup_unusable")
        warnings = await central.restore_to(settings, record, url, clean=True)
        after = await _counts(url)
        missing = sorted(name for name in (record.counts or {}) if name not in after)
        if missing:
            raise MoveError(f"{len(missing)} tables did not come back ({', '.join(missing[:5])}): the project stays archived", "mismatch")
        bound = await manager.bind_database(project.id, url=url, mode="external")
        project.details = {key: value for key, value in (project.details or {}).items() if key != "archive"}
        project.details["resumed_from"] = {"backup_id": record.id, "at": datetime.now(UTC).isoformat(timespec="seconds")}
        await project.save()
    except (MoveError, ProjectError, DataSourceError, OSError, central.BackupError) as error:
        logger.error("resuming %s failed: %s", project.id, error)
        raise ProjectError(f"the project stays archived: {error}", getattr(error, "code", "resume_failed")) from error
    finally:
        _moving.discard(project.id)
    await unpause(project.id)
    await manager._invalidate(project)  # noqa: SLF001
    logger.info("resumed %s from %s in %.0fs", project.id, record.id, time.monotonic() - started)
    return {
        "resumed": True,
        "backup_id": record.id,
        "tables": len(after),
        "rows": sum(after.values()),
        "seconds": round(time.monotonic() - started),
        "warnings": (warnings or "")[-500:],
        "database": bound,
    }
