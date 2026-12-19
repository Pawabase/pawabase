"""Archive a quiet instance: keep its data in the backup bucket, pause it, and bring it back when its owner resumes.

Cloud pauses a project that has had no traffic for days. Archiving takes a whole sealed dump of every service database, reads it back, pins
it, and only then records the pause. The databases themselves stay: this instance is one project, and dropping them would take the other
services with them. Resuming restores that set in place (tendo's own backup history is left alone) and lifts the pause.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime
from typing import Any

from tendo.container import Tendo
from tendo.databases import restore as restoring
from tendo.databases import service as backups
from tendo.databases.tools import BackupError
from tendo.instance import project as projects
from tendo.platform.errors import AgentError

logger = logging.getLogger("tendo.archive")

_busy: set[str] = set()


async def archive_database(t: Tendo, ref: str, *, check: bool = False) -> dict[str, Any]:
    """Keep the instance's data in the backup bucket and pause it until :func:`resume_database`.

    In order: every environment is put in the paused state and the services are given time to see it; a whole set is taken, sealed, stored
    and **read back**; the copy is pinned (retention never removes it); only then is the archive recorded.

    Any failure before that lifts the pause and leaves the instance as it was. *check* only reports whether it could be archived.
    """
    projects.check_ref(t, ref)
    project = await projects.row(t)
    if not backups.enabled(t):
        raise AgentError("database backups are off, so there is nowhere to keep the data", status=409, code="backups_off")
    if (project.details or {}).get("archive"):
        raise AgentError("the project is archived already", status=409, code="archived")
    if check:
        return {"archivable": True, "databases": [d.service for d in t.settings.database_set()]}
    if t.settings.project_ref in _busy:
        raise AgentError("the project is being archived already", status=409, code="busy")
    _busy.add(t.settings.project_ref)
    kept = await projects.pause(t)
    paused = False
    try:
        await asyncio.sleep(t.settings.settle_seconds)
        record = await backups.take(t, trigger="pause", note="Paused for inactivity", actor="archive", pin=True)
        if record.status != "complete":
            raise AgentError(f"the copy could not be made, so nothing was changed: {record.error}", status=409, code="backup_failed")
        read_back = await backups.verify(t, record, actor="archive")
        if not read_back["ok"]:
            raise AgentError(f"the copy does not read back, so nothing was changed: {read_back['detail']}", status=409, code="verify_failed")
        project = await projects.row(t)
        project.details = {
            **(project.details or {}),
            "archive": {
                "backup_id": record.id,
                "at": datetime.now(UTC).isoformat(timespec="seconds"),
                "bytes": record.dump_bytes,
            },
        }
        await project.save(update_fields=["details"])
        paused = True
    except (AgentError, BackupError) as error:
        logger.error("archiving %s failed: %s", t.settings.project_ref, error)
        if isinstance(error, AgentError):
            raise
        raise AgentError(f"the project stays as it was: {error}", status=409, code="archive_failed") from error
    finally:
        _busy.discard(t.settings.project_ref)
        if not paused:
            await projects.put_back(t, kept)
    logger.info("archived %s into %s (%d bytes)", t.settings.project_ref, record.id, record.dump_bytes)
    return {"archived": True, "backup_id": record.id, "bytes": record.dump_bytes, "tables": len(record.counts or {})}


async def resume_database(t: Tendo, ref: str, url: str = "", backup_id: str | None = None) -> dict[str, Any]:
    """Put an archived instance's data back from the pinned set and lift the pause.

    *url* is accepted for the old body and ignored: the databases of this instance already exist. The copy in the bucket is kept either way.
    """
    del url
    projects.check_ref(t, ref)
    project = await projects.row(t)
    archive = (project.details or {}).get("archive") or {}
    wanted = backup_id or archive.get("backup_id")
    if not wanted:
        raise AgentError("the project is not archived", status=409, code="not_archived")
    if t.settings.project_ref in _busy:
        raise AgentError("the project is being resumed already", status=409, code="busy")
    _busy.add(t.settings.project_ref)
    started = time.monotonic()
    try:
        record = await backups.find(wanted)
        if record.status != "complete":
            raise AgentError(f"backup {record.id} is {record.status}, not complete", status=409, code="backup_unusable")
        report = await restoring.restore(t, record, actor="archive", safety_backup=True)
        project = await projects.row(t)
        details = {key: value for key, value in (project.details or {}).items() if key != "archive"}
        details["resumed_from"] = {"backup_id": record.id, "at": datetime.now(UTC).isoformat(timespec="seconds")}
        project.details = details
        await project.save(update_fields=["details"])
    except (AgentError, BackupError) as error:
        logger.error("resuming %s failed: %s", t.settings.project_ref, error)
        if isinstance(error, AgentError):
            raise
        raise AgentError(f"the project stays archived: {error}", status=409, code="resume_failed") from error
    finally:
        _busy.discard(t.settings.project_ref)
    environments = []
    try:
        environments = await t.services.environments()
        kept = {e["name"]: (e.get("settings") or {}).get("maintenance") for e in environments}
        await projects.put_back(t, {name: None if (value or {}).get("paused") else value for name, value in kept.items()})
    except Exception as error:  # noqa: BLE001
        logger.warning("could not lift the pause after resume: %s", error)
    logger.info("resumed %s from %s in %.0fs", t.settings.project_ref, record.id, time.monotonic() - started)
    return {
        "resumed": True,
        "backup_id": record.id,
        "seconds": round(time.monotonic() - started),
        "warnings": (report.get("warnings") or "")[-500:],
        "history_kept": report.get("history_kept") or [],
    }
