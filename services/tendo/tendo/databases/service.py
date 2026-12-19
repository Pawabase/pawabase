"""Database backups: one ``pg_dump`` of every service's database, kept as one set outside the instance.

A set lives in the bucket, under ``TENDO_BACKUP_PREFIX``, at

    <owner>/<project>--<project id>/<year>/<month>/<day>/<time>--<backup id>/<service>.dump[.sealed]
    <owner>/<project>--<project id>/<year>/<month>/<day>/<time>--<backup id>/manifest.json

so browsing shows who owns what: the organisation, then the project, then the day. The manifest says everything about the set in plain text
(owner, versions, each file's size and checksum, how it is sealed) and holds no data and no secret. The dumps are sealed
(``databases.sealed``) before they leave the machine unless ``backup_encrypt`` is off.

The list of backups is ``DatabaseBackup`` in tendo's own database. Each manifest also stands alone: :func:`adopt` puts a set found in the
bucket back on the list, which is how a new machine learns of the backups of the one it replaces.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sillo.storage.base import Driver

from tendo import VERSION
from tendo.container import Tendo
from tendo.databases import sealed, tools
from tendo.databases.models import DatabaseBackup, DatabaseBackupLog
from tendo.databases.schedule import (
    NOT_INCLUDED,
    allowance,
    latest_slot,
    need_plan,
    next_slot,
    schedule_line,
    schedule_of,
)
from tendo.databases.tools import BackupError
from tendo.instance import project as projects
from tendo.instance.models import Project
from tendo.instance.project import owner_of

logger = logging.getLogger("tendo.backups")

#: A running backup this old is taken as dead (its process went away), so the next run can try again.
STALE_AFTER = timedelta(hours=3)
#: A failed backup is tried again after this, not after a whole interval.
RETRY_AFTER = timedelta(hours=1)
FORMAT = "pawabase-database-backup/2"
#: Copies the plan never withholds: a restore's own safety copy, and the copy a pause is made from.
ALWAYS = ("before-restore", "pause")


# ── where things are ───────────────────────────────────────────────────


def enabled(t: Tendo) -> bool:
    return t.has_store and bool(t.settings.database_admin_url)


def driver(t: Tendo) -> Driver:
    if not enabled(t):
        raise BackupError("database backups are off: set TENDO_DATABASE_ADMIN_URL and TENDO_S3_ENDPOINT, _ACCESS_KEY, _SECRET_KEY and _BUCKET")
    if t.settings.backup_encrypt and t.settings.secret == "change-me-in-production":
        raise BackupError("set TENDO_SECRET: backups are sealed with a key made from it")
    return t.store("")


def seal_key(t: Tendo) -> bytes:
    return sealed.project_key(t.settings.secret, t.settings.project_ref)


def part(text: str, fallback: str) -> str:
    """A folder name made of what a person would call it: lower case, letters, digits, dots, dashes and underscores."""
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", str(text or "").lower()).strip("-.")[:60]
    return cleaned or fallback


def home(owner_slug: str, project_slug: str, project_id: str) -> str:
    return f"{part(owner_slug, 'unowned')}/{part(project_slug, 'project')}--{part(project_id, 'id')}"


def layout(owner_slug: str, project_slug: str, project_id: str, when: datetime, backup_id: str) -> tuple[str, str]:
    """The folder of a set, and the key of its manifest."""
    folder = f"{home(owner_slug, project_slug, project_id)}/{when:%Y}/{when:%m}/{when:%d}/{when:%Y%m%dT%H%M%SZ}--{backup_id}"
    return folder, f"{folder}/manifest.json"


def view(backup: DatabaseBackup) -> dict[str, Any]:
    """A backup as the list shows it: who owns it first."""
    return {
        "id": backup.id,
        "owner": backup.owner_name or backup.owner_slug or "(no owner recorded)",
        "owner_slug": backup.owner_slug,
        "owner_ref": backup.owner_ref,
        "project": backup.project_name or backup.project_slug,
        "project_slug": backup.project_slug,
        "project_id": backup.project_id,
        "trigger": backup.trigger,
        "note": backup.note,
        "status": backup.status,
        "taken_at": backup.started_at.isoformat() if backup.started_at else None,
        "dump_bytes": backup.dump_bytes,
        "stored_bytes": backup.stored_bytes,
        "encrypted": backup.encrypted,
        "databases": [{key: f.get(key) for key in ("service", "dump_bytes", "stored_bytes", "schemas")} for f in backup.files or []],
        "schemas": backup.schemas,
        "pg_version": backup.pg_version,
        "pawabase_version": backup.pawabase_version,
        "verified_at": backup.verified_at.isoformat() if backup.verified_at else None,
        "verify_status": backup.verify_status,
        "pinned": backup.pinned,
        "storage_key": backup.storage_key,
        "manifest_key": backup.manifest_key,
        "error": backup.error,
    }


# ── the log ─────────────────────────────────────────────────────────────


async def log(
    project: Project | None, kind: str, message: str, *, level: str = "info", backup_id: str = "", actor: str = "system",
    detail: dict[str, Any] | None = None, project_id: str = "",
) -> None:  # fmt: skip
    """One line in the backup log. Never raises: a log that fails must not fail the backup it describes."""
    try:
        await DatabaseBackupLog.create(
            project_id=project.id if project else project_id,
            project_slug=project.slug if project else "",
            owner_slug=owner_of(project)["slug"] if project else "",
            backup_id=backup_id,
            kind=kind,
            level=level,
            message=message[:400],
            actor=actor[:120],
            detail=detail or {},
        )
    except Exception as error:  # noqa: BLE001
        logger.warning("could not write the backup log: %s", error)


def log_view(row: DatabaseBackupLog) -> dict[str, Any]:
    return {
        "id": row.id,
        "at": row.created_at.isoformat() if row.created_at else None,
        "kind": row.kind,
        "level": row.level,
        "message": row.message,
        "actor": row.actor,
        "backup_id": row.backup_id,
        "detail": row.detail,
    }


async def log_listing(project_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
    rows = await DatabaseBackupLog.filter(project_id=project_id).order_by("-id").limit(limit)
    return [log_view(row) for row in rows]


async def health(t: Tendo, project: Project) -> dict[str, Any]:
    """Could the project be restored right now, in a few words: the answer the Backups page leads with."""
    now = datetime.now(UTC)
    schedule = schedule_of(t.settings, project)
    complete = DatabaseBackup.filter(project_id=project.id, status="complete")
    good = await complete.order_by("-started_at").first()
    last = await DatabaseBackup.filter(project_id=project.id).order_by("-started_at").first()
    age = (now - good.started_at).total_seconds() if good and good.started_at else None
    if not allowance(project)["allowed"]:
        state, message = "locked", NOT_INCLUDED
    elif not enabled(t):
        state, message = "unavailable", "Database backups are not switched on for this installation."
    elif last is not None and last.status == "running":
        state, message = "running", "A backup is being taken now."
    elif last is not None and last.status == "failed":
        state, message = "failing", f"The last backup failed: {last.error[:140] or 'no reason was recorded'}"
    elif good is not None and good.verify_status == "failed":
        state, message = "damaged", "The newest backup did not read back whole. Take another before you rely on it."
    elif not schedule["enabled"]:
        state, message = "off", "Automatic backups are off. Turn them on in Schedule, or back up now."
    elif good is None:
        state, message = "none", "No backup yet. The first one is taken in the next few minutes."
    elif good.started_at and good.started_at < latest_slot(schedule, now) - timedelta(hours=2):
        state, message = "overdue", "A scheduled backup is overdue."
    else:
        state, message = "ok", "Backed up on schedule."
    return {
        "status": state,
        "message": message,
        "last_good_at": good.started_at.isoformat() if good and good.started_at else None,
        "age_seconds": age,
        "next_at": next_slot(schedule, now).isoformat() if schedule["enabled"] else None,
        "schedule": {**schedule, "line": schedule_line(schedule)},
        "plan": allowance(project),
        "stored_bytes": sum(await complete.values_list("stored_bytes", flat=True)),
    }


# ── taking a backup ────────────────────────────────────────────────────


async def _dump_one(t: Tendo, store: Driver, record: DatabaseBackup, database: Any, work: Path) -> dict[str, Any]:
    """Dump, read back, seal and store one database of the set. Its files on this machine are gone when it answers."""
    url = tools.on_database(t.settings.database_admin_url, database.name)
    taken = datetime.now(UTC)
    dump = work / f"{database.service}.dump"
    await tools.dump(url, dump, str(work))
    size = dump.stat().st_size
    if record.dump_bytes + size > t.settings.backup_max_bytes:
        raise BackupError(f"the dumps are over the {t.settings.backup_max_bytes // 2**20} MB a backup may take (TENDO_BACKUP_MAX_BYTES)")
    schemas, record.pg_version = tools.toc(await tools.contents(dump))
    try:
        record.counts |= {f"{database.service}.{table}": rows for table, rows in (await tools.estimates(url)).items()}
    except Exception as error:  # noqa: BLE001 - the row guide is a nicety; a backup without it is still a backup
        logger.warning("row estimates for %s failed: %s", database.service, error)
    stored = dump
    if record.encrypted:
        stored = work / f"{database.service}.dump.sealed"
        digest, stored_size = await asyncio.to_thread(sealed.seal_file, dump, stored, seal_key(t))
        dump.unlink()
    else:
        digest, stored_size = await asyncio.to_thread(tools.sha256, stored), size
    key = f"{record.storage_key}/{stored.name}"
    record.files = [*record.files, {
        "service": database.service, "database": database.name, "key": key, "sha256": digest, "dump_bytes": size,
        "stored_bytes": stored_size, "schemas": schemas, "taken_at": taken.isoformat(),
    }]  # fmt: skip
    record.dump_bytes += size
    record.stored_bytes += stored_size
    record.schemas = [*record.schemas, *(f"{database.service}.{schema}" for schema in schemas)]
    await store.write(key, tools.file_chunks(stored), content_type="application/octet-stream")
    stored.unlink()
    info = await store.stat(key)
    if info.size != stored_size:
        raise BackupError(f"the bucket holds {info.size} bytes of {database.service} where {stored_size} were sent")
    return record.files[-1]


async def take(t: Tendo, *, trigger: str = "manual", note: str = "", actor: str = "", pin: bool = False) -> DatabaseBackup:
    """Back every database of the instance up as one set. Answers the record, ``complete`` or ``failed``.

    ``pin`` keeps it past retention (the copy a paused project is restored from is pinned)."""
    store = driver(t)  # raises when backups are off
    project = await projects.current(t)
    if trigger not in ALWAYS:
        need_plan(project)
    if t.busy:
        raise BackupError(f"a backup of {project.slug} is already running")
    t.busy = True
    started = datetime.now(UTC)
    owner = owner_of(project)
    try:
        record = await DatabaseBackup.create(
            project_id=project.id,
            project_slug=project.slug,
            project_name=project.name,
            owner_ref=owner["ref"][:64],
            owner_slug=owner["slug"][:63],
            owner_name=owner["name"],
            trigger=trigger,
            note=note[:300],
            status="running",
            started_at=started,
            encrypted=t.settings.backup_encrypt,
            pawabase_version=VERSION,
            pinned=pin,
        )
        record.storage_key, record.manifest_key = layout(owner["slug"], project.slug, project.id, started, record.id)
        await log(
            project, "backup", "Backup started" if trigger != "before-restore" else "Safety backup before a restore started",
            backup_id=record.id, actor=actor or "system", detail={"trigger": trigger},
        )  # fmt: skip
        try:
            with tempfile.TemporaryDirectory(prefix="pawabase-backup-") as workdir:
                for database in t.settings.database_set():
                    await _dump_one(t, store, record, database, Path(workdir))
            record.finished_at = datetime.now(UTC)
            manifest = json.dumps(_manifest(record, t.settings.s3_bucket), indent=2, sort_keys=True).encode()
            record.sha256 = hashlib.sha256(manifest).hexdigest()
            await store.write(record.manifest_key, tools.one_chunk(manifest), content_type="application/json")
            record.status = "complete"
            await record.save()
        except Exception as error:  # noqa: BLE001 - any failure is recorded on the backup and the half-made files are removed
            record.status, record.error = "failed", str(error)[:1500]
            record.finished_at = datetime.now(UTC)
            await record.save()
            await _remove_files(store, record)
            await log(
                project, "backup", f"Backup failed: {record.error[:300]}", level="error", backup_id=record.id, actor=actor or "system", detail={"trigger": trigger}
            )
            logger.warning("backup failed: %s", error)
            return record
    finally:
        t.busy = False
    await log(
        project, "backup", f"Backup complete, {record.stored_bytes / 1048576:.1f} MB stored", level="ok", backup_id=record.id, actor=actor or "system",
        detail={"trigger": trigger, "seconds": round((record.finished_at - started).total_seconds(), 1)},
    )  # fmt: skip
    try:
        await prune(t, project)
    except Exception as error:  # noqa: BLE001 - the backup is whole; old ones are tried again with the next
        logger.warning("could not remove old backups: %s", error)
    return record


def _manifest(record: DatabaseBackup, bucket: str) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "backup": record.id,
        "trigger": record.trigger,
        "note": record.note,
        "owner": {"ref": record.owner_ref, "slug": record.owner_slug, "name": record.owner_name},
        "project": {"id": record.project_id, "slug": record.project_slug, "name": record.project_name},
        "taken_at": record.started_at.isoformat() if record.started_at else None,
        "finished_at": record.finished_at.isoformat() if record.finished_at else None,
        "pawabase_version": record.pawabase_version,
        "postgres_version": record.pg_version,
        "dump": "pg_dump --format=custom --no-owner --no-privileges of each database (every schema), one after the other",
        "files": record.files,
        "schemas": record.schemas,
        "approx_rows": record.counts,
        "dump_bytes": record.dump_bytes,
        "stored_bytes": record.stored_bytes,
        "encrypted": record.encrypted,
        "sealing": {
            "cipher": "AES-256-GCM, 1 MiB chunks",
            "key": "derived per project (HKDF) from the instance's secret",
            "salt": "per file, in its header",
        } if record.encrypted else None,
        "restore": "open the files (tendo backups export <id> --to <folder>), then for each: "
        "pg_restore --no-owner --no-privileges --dbname=<new database> <file>",
        "bucket": bucket,
    }  # fmt: skip


# ── reading one back ───────────────────────────────────────────────────


async def find(backup_id: str) -> DatabaseBackup:
    found = await DatabaseBackup.get_or_none(id=backup_id)
    if found is None:
        raise BackupError(f"no backup {backup_id!r}")
    return found


async def read_manifest(t: Tendo, key: str) -> tuple[dict[str, Any], str]:
    raw = b"".join([chunk async for chunk in driver(t).read(key)])
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


async def export(t: Tendo, record: DatabaseBackup, folder: Path, services: list[str] | None = None) -> dict[str, Path]:
    """The set as plain ``pg_dump`` files in *folder*, one per service (opened, if sealed), each checked against its checksum."""
    if record.status != "complete":
        raise BackupError(f"backup {record.id} is {record.status}, not complete")
    unknown = set(services or ()) - {file["service"] for file in record.files}
    if unknown:
        raise BackupError(f"the backup holds no database of {', '.join(sorted(unknown))}")
    store = driver(t)
    folder.mkdir(parents=True, exist_ok=True)
    out: dict[str, Path] = {}
    for file in record.files:
        if services and file["service"] not in services:
            continue
        target = folder / f"{part(file['service'], 'database')}.dump"
        fetched = folder / f"{target.name}.fetched"
        digest = hashlib.sha256()
        with fetched.open("wb") as handle:
            async for data in store.read(file["key"]):
                digest.update(data)
                await asyncio.to_thread(handle.write, data)
        if digest.hexdigest() != file["sha256"]:
            fetched.unlink()
            raise BackupError(f"the stored file of {file['service']} does not match its checksum: it was damaged or changed")
        if record.encrypted:
            try:
                await asyncio.to_thread(sealed.open_file, fetched, target, seal_key(t))
            except sealed.SealedError as error:
                target.unlink(missing_ok=True)
                raise BackupError(f"{file['service']}: {error}") from error
            finally:
                fetched.unlink()
        else:
            fetched.replace(target)
        out[file["service"]] = target
    return out


async def verify(t: Tendo, record: DatabaseBackup, *, actor: str = "system") -> dict[str, Any]:
    """Read every file back, open it and read its contents: a backup that can't be restored is found now, not when needed."""
    ok, detail = True, ""
    try:
        for file in record.files or [{"service": None}]:  # one at a time: the whole set may not fit on this machine's disk twice
            with tempfile.TemporaryDirectory(prefix="pawabase-verify-") as workdir:
                dumps = await export(t, record, Path(workdir), [file["service"]] if file["service"] else None)
                schemas, _ = tools.toc(await tools.contents(dumps[file["service"]]))
                if schemas != file["schemas"]:
                    raise BackupError(f"the schemas of {file['service']} {schemas} are not the ones recorded {file['schemas']}")
        detail = f"readable; databases {', '.join(file['service'] for file in record.files)}"
    except Exception as error:  # noqa: BLE001 - any failure is the answer
        ok, detail = False, str(error)[:500]
    record.verified_at = datetime.now(UTC)
    record.verify_status = "ok" if ok else "failed"
    record.verify_detail = detail
    await record.save(update_fields=["verified_at", "verify_status", "verify_detail"])
    await log(
        await projects.row(t), "check", "Backup read back whole" if ok else f"Backup did not read back: {detail[:300]}",
        level="ok" if ok else "error", backup_id=record.id, actor=actor,
    )  # fmt: skip
    return {"ok": ok, "detail": detail}


async def _search(store: Driver, prefix: str, ending: str, depth: int) -> str | None:
    """The folder under *prefix* whose name ends with *ending*, looked for newest first."""
    folders: list[str] = []
    cursor = ""
    while True:
        page = await store.page(prefix, cursor=cursor, limit=1000)
        folders += page.prefixes
        cursor = page.cursor
        if not cursor:
            break
    for folder in sorted(set(folders), reverse=True):
        if folder.rstrip("/").endswith(ending):
            return folder
        if depth > 1 and (found := await _search(store, folder, ending, depth - 1)):
            return found
    return None


async def adopt(t: Tendo, *, backup_id: str = "", manifest_key: str = "") -> DatabaseBackup:
    """Put a set that is in the bucket but not on the list (a new machine, a lost list) back on it, from its manifest."""
    if not manifest_key:
        folder = await _search(driver(t), "", f"--{backup_id}", 6) if backup_id else None  # owner / project / year / month / day / set
        if folder is None:
            raise BackupError(f"no backup {backup_id!r} on the list or in the bucket")
        manifest_key = f"{folder}manifest.json"
    try:
        manifest, digest = await read_manifest(t, manifest_key)
    except Exception as error:
        raise BackupError(f"the manifest {manifest_key} can't be read: {error}") from error
    if manifest.get("format") != FORMAT:
        raise BackupError(f"{manifest_key} is not the manifest of a set of database backups")
    if manifest["project"]["id"] != t.settings.project_ref:
        raise BackupError("that backup belongs to another project")
    if known := await DatabaseBackup.get_or_none(id=manifest["backup"]):
        return known
    return await DatabaseBackup.create(
        id=manifest["backup"],
        project_id=manifest["project"]["id"],
        project_slug=manifest["project"]["slug"],
        project_name=manifest["project"]["name"],
        owner_ref=manifest["owner"]["ref"],
        owner_slug=manifest["owner"]["slug"],
        owner_name=manifest["owner"]["name"],
        trigger=manifest["trigger"],
        note=manifest["note"],
        status="complete",
        storage_key=manifest_key.rsplit("/", 1)[0],
        manifest_key=manifest_key,
        files=manifest["files"],
        schemas=manifest["schemas"],
        counts=manifest["approx_rows"],
        dump_bytes=manifest["dump_bytes"],
        stored_bytes=manifest["stored_bytes"],
        sha256=digest,
        encrypted=manifest["encrypted"],
        pg_version=manifest["postgres_version"],
        pawabase_version=manifest["pawabase_version"],
        started_at=datetime.fromisoformat(manifest["taken_at"]),
        finished_at=datetime.fromisoformat(manifest["finished_at"]),
        pinned=True,
    )


# ── keeping them tidy ──────────────────────────────────────────────────


async def _remove_files(store: Driver, record: DatabaseBackup) -> list[str]:
    """Remove a set's objects. Answers the keys that would not go."""
    left = []
    for key in [*(file["key"] for file in record.files or []), record.manifest_key]:
        if key:
            try:
                await store.delete(key)
            except Exception as error:  # noqa: BLE001 - try the rest
                logger.warning("could not remove %s: %s", key, error)
                left.append(key)
    return left


async def delete(t: Tendo, record: DatabaseBackup, *, actor: str = "system") -> None:
    left = await _remove_files(driver(t), record)
    record.status = "deleted"
    await record.save(update_fields=["status"])
    await log(
        await projects.row(t), "cleanup", f"Backup removed ({record.trigger}, taken {record.started_at:%Y-%m-%d %H:%M} UTC)",
        level="warn" if left else "info", backup_id=record.id, actor=actor, detail={"files_left": left} if left else {},
    )  # fmt: skip


async def prune(t: Tendo, project: Project) -> int:
    """Remove complete, unpinned backups older than the retention, always keeping the newest few. Answers how many went."""
    keep = schedule_of(t.settings, project)
    cutoff = datetime.now(UTC) - timedelta(days=keep["keep_days"])
    removed = 0
    records = await DatabaseBackup.filter(status="complete", project_id=project.id).order_by("-started_at")
    for record in records[keep["keep_last"] :]:
        if not record.pinned and record.started_at and record.started_at < cutoff:
            await delete(t, record)
            removed += 1
    return removed


async def listing(*, owner: str = "", project: str = "", status: str = "", limit: int = 200) -> list[dict[str, Any]]:
    query = DatabaseBackup.all()
    if owner:
        query = query.filter(owner_slug=owner)
    if project:
        query = query.filter(project_slug=project)
    if status:
        query = query.filter(status=status)
    return [view(record) for record in await query.order_by("-started_at").limit(limit)]


async def run_due(t: Tendo) -> int:
    """Take the scheduled backup whose time has come, and apply retention. Run by the loop every few minutes."""
    if not enabled(t):
        return 0
    now = datetime.now(UTC)
    project = await projects.current(t)
    for stale in await DatabaseBackup.filter(status="running", started_at__lt=now - STALE_AFTER):
        stale.status, stale.error = "failed", "it was running when its process went away"
        await stale.save(update_fields=["status", "error"])
        with contextlib.suppress(Exception):
            await _remove_files(driver(t), stale)
        await log(project, "backup", "A backup was running when its process went away", level="error", backup_id=stale.id)
    started = 0
    if not (project.details or {}).get("archive") and await _due(t, project, now):
        started = int((await take(t, trigger="scheduled", actor="schedule")).status == "complete")
    await prune(t, project)
    return started


async def _due(t: Tendo, project: Project, now: datetime) -> bool:
    schedule = schedule_of(t.settings, project)
    if not schedule["enabled"] or t.busy:
        return False
    last = await DatabaseBackup.filter(project_id=project.id).order_by("-started_at").first()
    if last is None or last.started_at is None:
        return True
    if last.status == "running":
        return False
    if last.status == "failed":
        return now - last.started_at >= RETRY_AFTER
    return last.started_at < latest_slot(schedule, now)
