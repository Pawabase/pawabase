"""Central database backups: one ``pg_dump`` of a project's whole database, kept in one bucket that Pawabase runs.

The bucket is apart from every project's own storage (in production, the Nobus object storage). A backup lives at

    <owner>/<project>--<project id>/<year>/<month>/<day>/<time>--<backup id>.dump[.sealed]
    <owner>/<project>--<project id>/<year>/<month>/<day>/<time>--<backup id>.manifest.json

so browsing the bucket shows who owns what: the organisation, then the project, then the day. The manifest says everything about the
backup in plain text (owner, project, versions, schemas, sizes, checksum, how it is sealed) and holds no data and no secret. The
dump itself is sealed (``backup.sealed``) before it leaves the server unless ``backup_encrypt`` is off.

The list of backups is the ``DatabaseBackup`` table in the installation's own database, so it survives the loss of any project's
database; each manifest in the bucket also stands alone, in case that list is ever lost.

A restore needs nothing from Pawabase but the master key: open the file (``backup.sealed.open_file``) and ``pg_restore`` it.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import tempfile
import time
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from pawabase_server import __version__
from pawabase_server.agent.service.move import tool_url
from pawabase_server.backup import scope, sealed
from pawabase_server.data.source import DataSource
from pawabase_server.db import models as db_models
from pawabase_server.db.models import (
    DatabaseBackup,
    DatabaseBackupLog,
    Project,
    ProjectDatabaseBinding,
)
from pawabase_server.infra.storage.s3 import S3Driver
from pawabase_server.projects import refs
from pawabase_server.projects.manager import ProjectManager
from pawabase_server.settings import Settings

logger = logging.getLogger("pawabase.backups")

DUMP_TIMEOUT = 45 * 60
RESTORE_TIMEOUT = 45 * 60
#: A running backup this old is taken as dead (its process went away), so the next run can try again.
STALE_AFTER = timedelta(hours=3)
#: A failed backup is tried again after this, not after a whole interval.
RETRY_AFTER = timedelta(hours=1)
CHUNK = 1024 * 1024
#: What the Postgres tools are given so a database that stops answering fails the backup instead of hanging it.
TOOL_ENV = {
    "PGCONNECT_TIMEOUT": "20",
    "PGOPTIONS": "-c lock_timeout=30000 -c statement_timeout=0 -c idle_in_transaction_session_timeout=0",
}
FORMAT = "pawabase-database-backup/1"

_running: set[str] = set()


class BackupError(RuntimeError):
    """A backup that can't be made, found, read or restored, and why."""


# ── where things are ───────────────────────────────────────────────────


def enabled(settings: Settings) -> bool:
    return bool(
        settings.backup_endpoint
        and settings.backup_access_key
        and settings.backup_secret_key
        and settings.backup_bucket
    )


def driver(settings: Settings) -> S3Driver:
    if not enabled(settings):
        raise BackupError(
            "central backups are off: set PAWABASE_BACKUP_ENDPOINT, _ACCESS_KEY, _SECRET_KEY and _BUCKET"
        )
    return S3Driver(
        bucket=settings.backup_bucket,
        endpoint=settings.backup_endpoint,
        region=settings.backup_region,
        access_key=settings.backup_access_key,
        secret_key=settings.backup_secret_key,
        prefix=settings.backup_prefix,
        path_style=settings.backup_path_style,
    )


def part(text: str, fallback: str) -> str:
    """A folder name made of what a person would call it: lower case, letters, digits, dots, dashes and underscores."""
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", str(text or "").lower()).strip("-.")[:60]
    return cleaned or fallback


def owner_of(project: Project) -> dict[str, str]:
    """The organisation the control plane says owns the project (empty values when it never said)."""
    owner = (project.details or {}).get("owner") or {}
    return {
        "ref": str(owner.get("ref") or ""),
        "slug": str(owner.get("slug") or ""),
        "name": str(owner.get("name") or ""),
    }


def layout(
    owner_slug: str,
    project_slug: str,
    project_id: str,
    when: datetime,
    backup_id: str,
    *,
    is_sealed: bool,
) -> tuple[str, str]:
    """The keys of a backup's file and of its manifest."""
    folder = f"{part(owner_slug, 'unowned')}/{part(project_slug, 'project')}--{part(project_id, 'id')}/{when:%Y}/{when:%m}/{when:%d}"
    stem = f"{when:%Y%m%dT%H%M%SZ}--{backup_id}"
    return f"{folder}/{stem}.dump{'.sealed' if is_sealed else ''}", f"{folder}/{stem}.manifest.json"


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
        "schemas": backup.schemas,
        "pg_version": backup.pg_version,
        "pawabase_version": backup.pawabase_version,
        "verified_at": backup.verified_at.isoformat() if backup.verified_at else None,
        "verify_status": backup.verify_status,
        "pinned": backup.pinned,
        "storage_key": backup.storage_key,
        "error": backup.error,
    }


# ── the log, and when backups run ──────────────────────────────────────

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


async def log(
    project: Project | None,
    kind: str,
    message: str,
    *,
    level: str = "info",
    backup_id: str = "",
    actor: str = "system",
    detail: dict[str, Any] | None = None,
    project_id: str = "",
) -> None:
    """One line in the project's backup log. Never raises: a log that fails must not fail the backup it describes."""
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


FREQUENCY_HOURS = {"hourly": 1, "daily": 24, "weekly": 168}
NOT_INCLUDED = "Database backups come with a paid plan. Upgrade to turn them on."


def allowance(project: Project) -> dict[str, Any]:
    """What the project's plan allows for database backups. A project with no plan limits (a self-hosted installation) may have any;
    one whose plan names the shortest time between backups may have them no more often than that, and none when it is 0 (Free).
    A project with limits that do not name it (not yet updated by the control plane, e.g. a stopped one) has none until they do."""
    limits = project.limits or {}
    if not limits:  # no plan at all: a self-hosted installation, which may back up as it likes
        return {"allowed": True, "every_hours": 1, "keep_days": 0, "frequencies": list(FREQUENCY_HOURS)}
    if "database_backup_every_hours" not in limits:  # a plan that has not said yet (limits not pushed to it): none until it does
        return {"allowed": False, "every_hours": 0, "keep_days": 0, "frequencies": []}
    hours = int(limits["database_backup_every_hours"] or 0)
    return {
        "allowed": hours > 0,
        "every_hours": hours,
        "keep_days": int(limits.get("database_backup_keep_days") or 0),
        "frequencies": [name for name, each in FREQUENCY_HOURS.items() if hours > 0 and each >= hours],
    }


def need_plan(project: Project) -> None:
    """Refuse a backup the plan does not include."""
    if not allowance(project)["allowed"]:
        raise BackupError(NOT_INCLUDED)


def schedule_of(settings: Settings, project: Project) -> dict[str, Any]:
    """The project's backup schedule: what its owner saved, or (until they turn it on) off, daily at 03:00 UTC with the installation's
    retention. Automatic backups are opt-in: nothing is scheduled until the owner switches it on."""
    plan = allowance(project)
    schedule = schedule_from(settings, (project.details or {}).get("backup_schedule") or {})
    if plan["allowed"] and schedule["frequency"] not in plan["frequencies"]:
        schedule["frequency"] = plan["frequencies"][0]  # a plan change moved the limit: the schedule follows it
    if plan["keep_days"]:
        schedule["keep_days"] = min(schedule["keep_days"] or plan["keep_days"], plan["keep_days"])
    schedule["enabled"] = schedule["enabled"] and plan["allowed"]
    return schedule


def schedule_from(settings: Settings, saved: dict[str, Any]) -> dict[str, Any]:
    frequency = saved.get("frequency") if saved.get("frequency") in ("hourly", "daily", "weekly") else "daily"
    return {
        "enabled": bool(saved.get("enabled", False)),
        "frequency": frequency,
        "hour": min(23, max(0, int(saved.get("hour", 3)))),
        "weekday": min(6, max(0, int(saved.get("weekday", 0)))),
        "keep_last": max(0, int(saved.get("keep_last", settings.backup_keep_last))),
        "keep_days": max(0, int(saved.get("keep_days", settings.backup_keep_days))),
    }


def clean_schedule(
    settings: Settings, body: dict[str, Any], project: Project | None = None
) -> dict[str, Any]:
    """A schedule as the page sends it, made safe to store, and within what the project's plan allows."""
    if body.get("frequency") not in ("hourly", "daily", "weekly"):
        raise BackupError("frequency is hourly, daily or weekly")
    if project is not None:
        plan = allowance(project)
        if not plan["allowed"]:
            raise BackupError(NOT_INCLUDED)
        if body["frequency"] not in plan["frequencies"]:
            raise BackupError(
                f"Your plan backs up at most every {plan['every_hours']} hours: choose {' or '.join(plan['frequencies'])}."
            )
        if plan["keep_days"] and int(body.get("keep_days") or 0) > plan["keep_days"]:
            raise BackupError(f"Your plan keeps backups for up to {plan['keep_days']} days.")
    return schedule_from(settings, body)


def latest_slot(schedule: dict[str, Any], now: datetime) -> datetime:
    """The most recent moment the schedule says a backup should have been taken."""
    if schedule["frequency"] == "hourly":
        return now.replace(minute=0, second=0, microsecond=0)
    slot = now.replace(hour=schedule["hour"], minute=0, second=0, microsecond=0)
    if schedule["frequency"] == "daily":
        return slot if slot <= now else slot - timedelta(days=1)
    slot -= timedelta(days=(slot.weekday() - schedule["weekday"]) % 7)
    return slot if slot <= now else slot - timedelta(days=7)


def next_slot(schedule: dict[str, Any], now: datetime) -> datetime:
    step = {"hourly": timedelta(hours=1), "daily": timedelta(days=1), "weekly": timedelta(days=7)}
    return latest_slot(schedule, now) + step[schedule["frequency"]]


def schedule_line(schedule: dict[str, Any]) -> str:
    if not schedule["enabled"]:
        return "Off"
    if schedule["frequency"] == "hourly":
        return "Every hour"
    at = f"{schedule['hour']:02d}:00 UTC"
    if schedule["frequency"] == "daily":
        return f"Every day at {at}"
    return f"Every {DAYS[schedule['weekday']]} at {at}"


async def health(settings: Settings, project: Project) -> dict[str, Any]:
    """Could the project be restored right now, in a few words: the answer the Backups page leads with."""
    now = datetime.now(UTC)
    schedule = schedule_of(settings, project)
    good = (
        await DatabaseBackup.filter(project_id=project.id, status="complete")
        .order_by("-started_at")
        .first()
    )
    last = await DatabaseBackup.filter(project_id=project.id).order_by("-started_at").first()
    age = (now - good.started_at).total_seconds() if good and good.started_at else None
    if not allowance(project)["allowed"]:
        state, message = "locked", NOT_INCLUDED
    elif not enabled(settings):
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
        "stored_bytes": sum(
            row.stored_bytes
            for row in await DatabaseBackup.filter(project_id=project.id, status="complete")
        ),
    }


# ── the Postgres tools ─────────────────────────────────────────────────


def libpq(url: str, workdir: str) -> tuple[str, dict[str, str]]:
    """The address as the Postgres tools take it, with the password moved out of it into the environment (a command line is public)."""
    address = urlsplit(tool_url(url, workdir))
    env: dict[str, str] = {}
    netloc = address.netloc
    if address.password is not None:
        env["PGPASSWORD"] = unquote(address.password)
        host = address.hostname or ""
        host = f"[{host}]" if ":" in host else host
        user = f"{quote(unquote(address.username or ''), safe='')}@" if address.username else ""
        netloc = f"{user}{host}" + (f":{address.port}" if address.port else "")
    return urlunsplit((address.scheme, netloc, address.path, address.query, "")), env


async def _run(args: list[str], env: dict[str, str], timeout: float) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, **TOOL_ENV, **env},
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except TimeoutError as error:
        process.kill()
        raise BackupError(
            f"{args[0]} took longer than {int(timeout // 60)} minutes and was stopped"
        ) from error
    return process.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


def _toc(listing: str) -> tuple[list[str], str]:
    """The schemas that hold something, and the server version, from ``pg_restore --list``. ``pg_dump`` does not list the default
    ``public`` schema as one it creates, so the schemas are read from the tables too."""
    found = set(re.findall(r"^\d+; \d+ \d+ SCHEMA - (\S+)", listing, re.M))
    found |= set(re.findall(r"^\d+; \d+ \d+ TABLE DATA (\S+) ", listing, re.M))
    found |= set(re.findall(r"^\d+; \d+ \d+ TABLE (?!DATA)(\S+) ", listing, re.M))
    version = re.search(r"Dumped from database version:? (\S+)", listing)
    return sorted(found - {"-"}), version.group(1) if version else ""


async def _estimates(url: str) -> dict[str, int]:
    """Rows per ``schema.table`` as Postgres estimates them (cheap, and only a guide)."""
    source = DataSource(url, alias=f"backup-{time.monotonic_ns() % 1_000_000}")
    try:
        await source.connect()
        rows = await source.fetch(
            "SELECT schemaname AS s, relname AS t, n_live_tup AS n FROM pg_stat_user_tables"
        )
        return {f"{row['s']}.{row['t']}": int(row["n"]) for row in rows}
    finally:
        await source.close()


async def _database_url(manager: ProjectManager, project: Project) -> str:
    binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
    if binding is None:
        raise BackupError(f"{project.slug} has no database to back up")
    try:
        return refs.resolve_ref(manager.box, binding.connection_ref)
    except refs.RefError as error:
        raise BackupError(
            f"the database address of {project.slug} can't be read: {error}"
        ) from error


async def _file_chunks(path: Path) -> AsyncIterator[bytes]:
    with path.open("rb") as handle:
        while data := await asyncio.to_thread(handle.read, CHUNK):
            yield data


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while data := handle.read(CHUNK):
            digest.update(data)
    return digest.hexdigest()


# ── taking a backup ────────────────────────────────────────────────────


async def take(
    settings: Settings,
    project: Project,
    *,
    trigger: str = "manual",
    note: str = "",
    manager: ProjectManager | None = None,
    actor: str = "",
    pin: bool = False,
) -> DatabaseBackup:
    """Back up the project's whole database into the central bucket. Answers the record, ``complete`` or ``failed``.

    ``pin`` keeps it past retention (the copy a paused project is restored from is pinned)."""
    store = driver(settings)  # raises when central backups are off
    if trigger not in ("before-restore", "pause"):  # a restore's own safety copy, and the copy a pause is made from, are never withheld
        need_plan(project)
    manager = manager or ProjectManager(settings)
    if project.id in _running:
        raise BackupError(f"a backup of {project.slug} is already running")
    _running.add(project.id)
    owner = owner_of(project)
    started = datetime.now(UTC)
    record = await DatabaseBackup.create(
        project_id=project.id,
        project_slug=project.slug,
        project_name=project.name,
        owner_ref=owner["ref"],
        owner_slug=owner["slug"],
        owner_name=owner["name"],
        trigger=trigger,
        note=note[:300],
        status="running",
        started_at=started,
        encrypted=settings.backup_encrypt,
        pawabase_version=__version__,
        pinned=pin,
    )
    keys: list[str] = []
    await log(
        project,
        "backup",
        "Backup started" if trigger != "before-restore" else "Safety backup before a restore started",
        backup_id=record.id,
        actor=actor if actor else "system",
        detail={"trigger": trigger},
    )
    try:
        url = await _database_url(manager, project)
        with tempfile.TemporaryDirectory(prefix="pawabase-backup-") as workdir:
            work = Path(workdir)
            dump = work / "database.dump"
            address, env = libpq(url, workdir)
            code, _, err = await _run(
                [
                    "pg_dump",
                    "--format=custom",
                    "--no-owner",
                    "--no-privileges",
                    f"--file={dump}",
                    f"--dbname={address}",
                ],
                env,
                DUMP_TIMEOUT,
            )
            if code != 0:
                raise BackupError(f"pg_dump failed: {err.strip()[-400:]}")
            record.dump_bytes = dump.stat().st_size
            if record.dump_bytes > settings.backup_max_bytes:
                raise BackupError(
                    f"the dump is {record.dump_bytes // 2**20} MB, over the {settings.backup_max_bytes // 2**20} MB one upload carries "
                    "(raise PAWABASE_BACKUP_MAX_BYTES, or build multipart upload)"
                )
            code, listing, err = await _run(["pg_restore", "--list", str(dump)], {}, 120)
            if code != 0:
                raise BackupError(f"the dump can't be read back: {err.strip()[-300:]}")
            record.schemas, record.pg_version = _toc(listing)
            try:
                record.counts = await _estimates(url)
            except Exception as error:  # noqa: BLE001 - the row guide is a nicety; a backup without it is still a backup
                logger.warning("row estimates for %s failed: %s", project.slug, error)
            stored = dump
            if settings.backup_encrypt:
                stored = work / "database.dump.sealed"
                await asyncio.to_thread(
                    sealed.seal_file,
                    dump,
                    stored,
                    sealed.project_key(settings.master_key, project.id),
                )
            record.sha256 = await asyncio.to_thread(_sha256, stored)
            record.stored_bytes = stored.stat().st_size
            record.storage_key, record.manifest_key = layout(
                owner["slug"],
                project.slug,
                project.id,
                started,
                record.id,
                is_sealed=settings.backup_encrypt,
            )
            keys = [record.storage_key]
            await store.write(
                record.storage_key, _file_chunks(stored), content_type="application/octet-stream"
            )
            info = await store.stat(record.storage_key)
            if info.size != record.stored_bytes:
                raise BackupError(
                    f"the bucket holds {info.size} bytes where {record.stored_bytes} were sent"
                )
            record.finished_at = datetime.now(UTC)
            manifest = _manifest(record, settings)
            keys.append(record.manifest_key)
            await store.write(
                record.manifest_key,
                _bytes(json.dumps(manifest, indent=2, sort_keys=True).encode()),
                content_type="application/json",
            )
        record.status = "complete"
        await record.save()
        await log(
            project,
            "backup",
            f"Backup complete, {record.stored_bytes / 1048576:.1f} MB stored",
            level="ok",
            backup_id=record.id,
            actor=actor or "system",
            detail={"trigger": trigger, "seconds": round((record.finished_at - started).total_seconds(), 1)},
        )
        logger.info(
            "backed up %s (%s MB stored) for %s",
            project.slug,
            record.stored_bytes // 2**20,
            owner["slug"] or "no owner",
        )
        await prune(settings, project.id)
    except Exception as error:  # noqa: BLE001 - any failure is recorded on the backup and the half-made files are removed
        record.status, record.error = "failed", str(error)[:1500]
        record.finished_at = datetime.now(UTC)
        await record.save()
        for key in keys:
            with contextlib.suppress(Exception):
                await store.delete(key)
        await log(
            project,
            "backup",
            f"Backup failed: {record.error[:300]}",
            level="error",
            backup_id=record.id,
            actor=actor or "system",
            detail={"trigger": trigger},
        )
        logger.warning("backup of %s failed: %s", project.slug, error)
    finally:
        _running.discard(project.id)
        await store.close()
    return record


async def _bytes(data: bytes) -> AsyncIterator[bytes]:
    yield data


def _manifest(record: DatabaseBackup, settings: Settings) -> dict[str, Any]:
    return {
        "format": FORMAT,
        "backup": record.id,
        "trigger": record.trigger,
        "note": record.note,
        "owner": {"ref": record.owner_ref, "slug": record.owner_slug, "name": record.owner_name},
        "project": {
            "id": record.project_id,
            "slug": record.project_slug,
            "name": record.project_name,
        },
        "taken_at": record.started_at.isoformat() if record.started_at else None,
        "finished_at": record.finished_at.isoformat() if record.finished_at else None,
        "pawabase_version": record.pawabase_version,
        "postgres_version": record.pg_version,
        "dump": "pg_dump --format=custom --no-owner --no-privileges (the whole database, every schema)",
        "schemas": record.schemas,
        "approx_rows": record.counts,
        "dump_bytes": record.dump_bytes,
        "stored_bytes": record.stored_bytes,
        "sha256": record.sha256,
        "encrypted": record.encrypted,
        "sealing": (
            {
                "cipher": "AES-256-GCM, 1 MiB chunks",
                "key": "derived per project (HKDF) from the installation's master key",
                "salt": "per file, in its header",
            }
            if record.encrypted
            else None
        ),
        "restore": "open the file (pawabase-server backups export <id>), then: pg_restore --no-owner --no-privileges --dbname=<new database> <file>",
        "bucket": settings.backup_bucket,
    }


# ── reading one back ───────────────────────────────────────────────────


async def find(backup_id: str) -> DatabaseBackup:
    found = await DatabaseBackup.get_or_none(id=backup_id)
    if found is None:
        raise BackupError(f"no backup {backup_id!r}")
    return found


async def _fetch(settings: Settings, record: DatabaseBackup, target: Path) -> None:
    """The stored object into *target*, checked against its checksum."""
    if record.status != "complete":
        raise BackupError(f"backup {record.id} is {record.status}, not complete")
    store = driver(settings)
    digest = hashlib.sha256()
    try:
        with target.open("wb") as handle:
            async for data in store.read(record.storage_key):
                digest.update(data)
                handle.write(data)
    finally:
        await store.close()
    if digest.hexdigest() != record.sha256:
        raise BackupError("the stored file does not match its checksum: it was damaged or changed")


async def export(settings: Settings, record: DatabaseBackup, target: Path) -> Path:
    """The backup as a plain ``pg_dump`` file at *target* (opened, if it was sealed), ready for ``pg_restore``."""
    with tempfile.TemporaryDirectory(prefix="pawabase-backup-") as workdir:
        fetched = Path(workdir) / "stored"
        await _fetch(settings, record, fetched)
        if record.encrypted:
            try:
                await asyncio.to_thread(
                    sealed.open_file,
                    fetched,
                    target,
                    sealed.project_key(settings.master_key, record.project_id),
                )
            except sealed.SealedError as error:
                raise BackupError(str(error)) from error
        else:
            await asyncio.to_thread(fetched.replace, target)
    return target


async def verify(
    settings: Settings, record: DatabaseBackup, *, actor: str = "system"
) -> dict[str, Any]:
    """Read the backup back, open it and read its table of contents: a backup that can't be restored is found now, not when needed."""
    ok, detail = True, ""
    try:
        with tempfile.TemporaryDirectory(prefix="pawabase-verify-") as workdir:
            dump = await export(settings, record, Path(workdir) / "database.dump")
            code, listing, err = await _run(["pg_restore", "--list", str(dump)], {}, 120)
            if code != 0:
                raise BackupError(f"pg_restore can't read it: {err.strip()[-300:]}")
            schemas, _ = _toc(listing)
            if record.schemas and schemas != record.schemas:
                raise BackupError(
                    f"its schemas {schemas} are not the ones recorded {record.schemas}"
                )
            detail = f"readable; schemas {', '.join(schemas)}"
    except Exception as error:  # noqa: BLE001 - any failure is the answer
        ok, detail = False, str(error)[:500]
    record.verified_at = datetime.now(UTC)
    record.verify_status = "ok" if ok else "failed"
    record.verify_detail = detail
    await record.save()
    await log(
        await Project.get_or_none(id=record.project_id),
        "check",
        "Backup read back whole" if ok else f"Backup did not read back: {detail[:300]}",
        level="ok" if ok else "error",
        backup_id=record.id,
        actor=actor,
        project_id=record.project_id,
    )
    return {"ok": ok, "detail": detail}


async def restore_to(
    settings: Settings, record: DatabaseBackup, target_url: str, *, clean: bool = False
) -> str:
    """Restore the backup into the database at *target_url* (a new, empty one unless ``clean``). Answers pg_restore's warnings."""
    with tempfile.TemporaryDirectory(prefix="pawabase-restore-") as workdir:
        dump = await export(settings, record, Path(workdir) / "database.dump")
        address, env = libpq(target_url, workdir)
        args = ["pg_restore", "--no-owner", "--no-privileges", f"--dbname={address}", str(dump)]
        if clean:
            args[1:1] = ["--clean", "--if-exists"]
        code, _, err = await _run(args, env, RESTORE_TIMEOUT)
        if code not in (
            0,
            1,
        ):  # 1: it went on past errors it reported (an extension that was already there)
            raise BackupError(f"pg_restore failed: {err.strip()[-400:]}")
        return err.strip()[-1500:]


# ── bringing one back, in place ────────────────────────────────────────

_SKIPPED = re.compile(
    r"^\d+; \d+ \d+ (SCHEMA|EXTENSION|(COMMENT|ACL|SEC LABEL) - (SCHEMA|EXTENSION)) "
)
_TABLE_ENTRY = re.compile(r"^\d+; \d+ \d+ TABLE (?!DATA)(\S+) (\S+) ", re.M)
_SAFE_NAME = re.compile(r"^[a-z0-9_]+$")


def history_tables() -> set[str]:
    """The names of the tables that hold history (``backup.scope``): a restore reads their names, never their rows."""
    names = {getattr(db_models, name)._meta.db_table for name in scope.HISTORY}
    return {name for name in names if _SAFE_NAME.match(name)}


def restore_list(listing: str, keep: set[str]) -> tuple[str, int]:
    """``pg_restore --list`` output with everything that must stay as it is taken out: schemas and extensions (they exist already, and
    dropping an extension drops its columns) and every object of a history table. Answers the list and how many entries went."""
    kept, removed = [], 0
    for line in listing.splitlines():
        if line.startswith(";") or not line.strip():
            kept.append(line)
        elif _SKIPPED.match(line) or any(token in keep for token in line.split()[3:]):
            kept.append(f";{line}")
            removed += 1
        else:
            kept.append(line)
    return "\n".join(kept) + "\n", removed


async def _plan(url: str, record: DatabaseBackup, listing: str) -> dict[str, Any]:
    """What a restore would touch in the live database: the history tables it will leave, the objects that belong to them, the
    links from them it must lift for a moment, and the tables made since the backup that it will remove."""
    schemas = [name for name in record.schemas if re.match(r"^[A-Za-z0-9_]+$", name)]
    if not schemas:
        raise BackupError("the backup names no schemas to restore")
    wanted = history_tables()
    quoted = ", ".join(f"'{name}'" for name in sorted(wanted))
    in_schemas = ", ".join(f"'{name}'" for name in schemas)
    source = DataSource(url, alias=f"restore-{time.monotonic_ns() % 1_000_000}")
    try:
        await source.connect()
        tables = await source.fetch(
            "SELECT c.oid::bigint AS oid, n.nspname AS s, c.relname AS t FROM pg_class c "
            "JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE c.relkind IN ('r','p') AND n.nspname IN ({in_schemas}) AND c.relname IN ({quoted})"
        )
        oids = ", ".join(str(row["oid"]) for row in tables) or "0"
        names = {row["t"] for row in tables}
        for sql in (
            f"SELECT i.relname AS n FROM pg_index x JOIN pg_class i ON i.oid = x.indexrelid WHERE x.indrelid IN ({oids})",
            f"SELECT conname AS n FROM pg_constraint WHERE conrelid IN ({oids})",
            "SELECT s.relname AS n FROM pg_class s JOIN pg_depend d ON d.objid = s.oid AND d.deptype IN ('a','i') "
            f"WHERE s.relkind = 'S' AND d.refobjid IN ({oids})",
        ):
            names |= {row["n"] for row in await source.fetch(sql)}
        links = await source.fetch(
            "SELECT c.conrelid::regclass::text AS t, c.conname AS n, pg_get_constraintdef(c.oid) AS d FROM pg_constraint c "
            f"WHERE c.contype = 'f' AND c.conrelid IN ({oids}) AND c.confrelid NOT IN ({oids})"
        )
        live = await source.fetch(
            "SELECT n.nspname AS s, c.relname AS t FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE c.relkind IN ('r','p') AND n.nspname IN ({in_schemas}) "
            "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')"
        )
    finally:
        await source.close()
    in_dump = {(schema, table) for schema, table in _TABLE_ENTRY.findall(listing)}
    extra = sorted(
        f"{row['s']}.{row['t']}"
        for row in live
        if (row["s"], row["t"]) not in in_dump and row["t"] not in wanted
    )
    return {"keep": names, "history": sorted(row["t"] for row in tables), "links": links, "extra": extra}


async def restore(
    settings: Settings,
    record: DatabaseBackup,
    *,
    manager: ProjectManager | None = None,
    actor: str = "system",
    dry_run: bool = False,
    safety_backup: bool = True,
) -> dict[str, Any]:
    """Put the project's database back as the backup had it, in place, leaving history as it is.

    Everything the dump holds is restored (the application's tables, definitions, settings, users, keys) except the history tables
    (``backup.scope``: request logs, runs, the audit trail ...), which keep every row they have: a log can't be rewound. Tables made
    since the backup are removed. The restore is one transaction, so it happens whole or not at all; first the database is backed up
    as it is (a ``before-restore`` backup), so a restore can itself be undone. ``dry_run`` reports what would change and changes nothing.
    """
    manager = manager or ProjectManager(settings)
    project = await Project.get_or_none(id=record.project_id)
    if project is None:
        raise BackupError("the project of this backup no longer exists: restore it into a new database instead")
    if record.status != "complete":
        raise BackupError(f"backup {record.id} is {record.status}, not complete")
    if project.id in _running:
        raise BackupError(f"a backup or restore of {project.slug} is already running")
    url = await _database_url(manager, project)
    with tempfile.TemporaryDirectory(prefix="pawabase-restore-") as workdir:
        work = Path(workdir)
        dump = await export(settings, record, work / "database.dump")
        code, listing, err = await _run(["pg_restore", "--list", str(dump)], {}, 120)
        if code != 0:
            raise BackupError(f"the backup can't be read: {err.strip()[-300:]}")
        plan = await _plan(url, record, listing)
        report = {
            "backup_id": record.id,
            "history_kept": plan["history"],
            "tables_removed": plan["extra"],
            "dry_run": dry_run,
            "safety_backup_id": "",
            "warnings": "",
        }
        if dry_run:
            return report
        await log(
            project,
            "restore",
            f"Restore of the backup from {record.started_at:%Y-%m-%d %H:%M} UTC started",
            backup_id=record.id,
            actor=actor,
            detail={"history_kept": len(plan["history"]), "tables_removed": plan["extra"]},
        )
        try:
            if safety_backup:
                safety = await take(
                    settings,
                    project,
                    trigger="before-restore",
                    note=f"Before restoring {record.id}",
                    manager=manager,
                    actor=actor,
                )
                if safety.status != "complete":
                    raise BackupError(f"the safety backup failed, so nothing was restored: {safety.error}")
                report["safety_backup_id"] = safety.id
            if project.id in _running:
                raise BackupError(f"a backup or restore of {project.slug} is already running")
            _running.add(project.id)
            try:
                kept, _ = restore_list(listing, plan["keep"])
                (work / "restore.list").write_text(kept)
                address, env = libpq(url, workdir)
                source = DataSource(url, alias=f"restore-{time.monotonic_ns() % 1_000_000}")
                try:
                    await source.connect()
                    for link in plan["links"]:
                        await source.execute(f'ALTER TABLE {link["t"]} DROP CONSTRAINT IF EXISTS "{link["n"]}"')
                    for name in plan["extra"]:
                        schema, table = name.split(".", 1)
                        await source.execute(f'DROP TABLE IF EXISTS "{schema}"."{table}" CASCADE')
                    code, _, err = await _run(
                        [
                            "pg_restore",
                            "--clean",
                            "--if-exists",
                            "--single-transaction",
                            "--exit-on-error",
                            "--no-owner",
                            "--no-privileges",
                            f"--use-list={work / 'restore.list'}",
                            f"--dbname={address}",
                            str(dump),
                        ],
                        env,
                        RESTORE_TIMEOUT,
                    )
                    for link in plan["links"]:
                        with contextlib.suppress(Exception):
                            await source.execute(
                                f'ALTER TABLE {link["t"]} ADD CONSTRAINT "{link["n"]}" {link["d"]} NOT VALID'
                            )
                finally:
                    await source.close()
                if code != 0:
                    raise BackupError(f"pg_restore failed, and nothing was changed: {err.strip()[-500:]}")
                report["warnings"] = err.strip()[-800:]
            finally:
                _running.discard(project.id)
        except Exception as error:
            await log(
                project,
                "restore",
                f"Restore failed: {str(error)[:300]}",
                level="error",
                backup_id=record.id,
                actor=actor,
            )
            raise
    await log(
        project,
        "restore",
        f"Restored the backup from {record.started_at:%Y-%m-%d %H:%M} UTC; history kept",
        level="ok",
        backup_id=record.id,
        actor=actor,
        detail={"safety_backup": report["safety_backup_id"], "history_tables_kept": len(plan["history"])},
    )
    return report


# ── keeping them tidy ──────────────────────────────────────────────────


async def delete(settings: Settings, record: DatabaseBackup, *, actor: str = "system") -> None:
    store = driver(settings)
    try:
        for key in (record.storage_key, record.manifest_key):
            if key:
                with contextlib.suppress(Exception):
                    await store.delete(key)
    finally:
        await store.close()
    record.status = "deleted"
    await record.save()
    await log(
        await Project.get_or_none(id=record.project_id),
        "cleanup",
        f"Backup removed ({record.trigger}, taken {record.started_at:%Y-%m-%d %H:%M} UTC)",
        backup_id=record.id,
        actor=actor,
        project_id=record.project_id,
    )


async def prune(settings: Settings, project_id: str | None = None) -> int:
    """Remove complete, unpinned backups older than the retention, always keeping the newest few. Answers how many went."""
    query = DatabaseBackup.filter(status="complete")
    if project_id:
        query = query.filter(project_id=project_id)
    by_project: dict[str, list[DatabaseBackup]] = {}
    for record in await query.order_by("-started_at"):
        by_project.setdefault(record.project_id, []).append(record)
    removed = 0
    for found, records in by_project.items():
        project = await Project.get_or_none(id=found)
        keep = schedule_of(settings, project) if project else schedule_from(settings, {})
        cutoff = datetime.now(UTC) - timedelta(days=keep["keep_days"])
        for record in records[keep["keep_last"] :]:
            if not record.pinned and record.started_at and record.started_at < cutoff:
                await delete(settings, record)
                removed += 1
    return removed


async def listing(
    *, owner: str = "", project: str = "", status: str = "", limit: int = 200
) -> list[dict[str, Any]]:
    query = DatabaseBackup.all()
    if owner:
        query = query.filter(owner_slug=owner)
    if project:
        query = query.filter(project_slug=project)
    if status:
        query = query.filter(status=status)
    return [view(record) for record in await query.order_by("-started_at").limit(limit)]


async def run_due(settings: Settings, *, limit: int = 2) -> int:
    """Back up the projects whose last backup is older than the interval, a couple at a time. Run by the scheduler's leader."""
    if not enabled(settings):
        return 0
    now = datetime.now(UTC)
    for stale in await DatabaseBackup.filter(status="running", started_at__lt=now - STALE_AFTER):
        stale.status, stale.error = "failed", "it was running when its process went away"
        await stale.save()
        await log(
            await Project.get_or_none(id=stale.project_id),
            "backup",
            "A backup was running when its process went away",
            level="error",
            backup_id=stale.id,
            project_id=stale.project_id,
        )
    manager = ProjectManager(settings)
    due: list[tuple[datetime, Project]] = []
    for project in await Project.filter(status="ready"):
        binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
        if binding is None or binding.provider != "postgres":
            continue
        schedule = schedule_of(settings, project)
        if not schedule["enabled"]:
            continue
        last = await DatabaseBackup.filter(project_id=project.id).order_by("-started_at").first()
        if last is None or last.started_at is None:
            due.append((datetime.min.replace(tzinfo=UTC), project))
        elif last.status == "running":
            continue
        elif last.status == "failed":
            if now - last.started_at >= RETRY_AFTER:
                due.append((last.started_at, project))
        elif last.started_at < latest_slot(schedule, now):
            due.append((last.started_at, project))
    started = 0
    for _, project in sorted(due, key=lambda item: item[0])[:limit]:
        record = await take(
            settings, project, trigger="scheduled", manager=manager, actor="schedule"
        )
        started += record.status == "complete"
    await prune(settings)
    return started
