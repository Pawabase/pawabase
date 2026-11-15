"""Saved backups: taken on demand or on a schedule, kept in object storage, checked, pruned and restored.

A snapshot is the same document ``app.backups`` produces, gzipped into the platform's storage under
``<env>/_backups/``. Its own checksum covers the document; the digest kept beside it covers the stored
bytes, so damage is found whether the storage or the document went wrong.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from pawabase_server.backup import backups
from pawabase_server.db.models import BackupSchedule, BackupSnapshot, Environment
from pawabase_server.projects import quotas

if TYPE_CHECKING:
    from pawabase_server.platform import Platform

log = logging.getLogger("pawabase.snapshots")

BUCKET = "_backups"
FREQUENCIES = ("hourly", "daily", "weekly")
#: How long between scheduled snapshots, by frequency.
INTERVALS = {"hourly": timedelta(hours=1), "daily": timedelta(days=1), "weekly": timedelta(days=7)}
#: A schedule is overdue when its newest good snapshot is older than this many intervals (plus an hour for the run itself).
OVERDUE_AFTER = 2
#: Scheduled snapshots are the only ones retention removes.
PRUNED = "scheduled"


class SnapshotError(Exception):
    """A snapshot that can't be taken, read or trusted, and why."""


async def _driver(platform: Platform, env: str) -> Any:
    return platform.storage.driver(await platform.state(env), BUCKET)


async def _chunks(data: bytes) -> AsyncIterator[bytes]:
    yield data


def _key(snapshot_id: str) -> str:
    return f"{snapshot_id}.json.gz"


async def take(
    platform: Platform,
    env: str,
    *,
    include: list[str] | None = None,
    name: str = "",
    note: str = "",
    trigger: str = "manual",
) -> BackupSnapshot:
    environment = await Environment.get(name=env)
    state = await platform.state(env)
    replaces = None
    if trigger == "manual":
        await quotas.check_backups(state)
    else:
        # At the plan's limit a scheduled snapshot takes the place of the oldest one. That one goes only once the new one is
        # safely stored and read back: a failed run must never leave fewer backups than it found.
        replaces = await quotas.oldest_backup_to_replace(state)
    parts = backups.parse_parts(include)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    snapshot = await BackupSnapshot.create(
        env=env,
        name=name or f"{trigger.replace('-', ' ').capitalize()} · {stamp}",
        note=note,
        trigger=trigger,
        include=parts,
        status="running",
    )
    try:
        document = await backups.create_backup(platform, environment, parts)
        raw = gzip.compress(json.dumps(document, separators=(",", ":")).encode(), 6)
        driver = await _driver(platform, env)
        await driver.write(_key(snapshot.id), _chunks(raw), content_type="application/gzip")
        snapshot.size_bytes = len(raw)
        snapshot.checksum = hashlib.sha256(raw).hexdigest()
        snapshot.storage_key = _key(snapshot.id)
        snapshot.counts = backups.summarise(document)
        snapshot.status = "complete"
    except Exception as exc:
        snapshot.status = "failed"
        snapshot.error = str(exc)[:500]
        log.warning("snapshot of %s failed: %s", env, exc)
    await snapshot.save()
    if snapshot.status == "complete":
        # Read it back now, the way a restore would. A file that cannot be read is found today, not on the day it is needed.
        verdict = await verify(platform, snapshot)
        if not verdict["ok"]:
            snapshot.status = "failed"
            snapshot.error = f"it was stored but could not be read back: {verdict['error']}"[:500]
            await snapshot.save()
    if snapshot.status == "complete" and replaces is not None and replaces.id != snapshot.id:
        await remove(platform, replaces)
    await _announce(platform, snapshot)
    return snapshot


async def _announce(platform: Platform, snapshot: BackupSnapshot) -> None:
    """Tell the environment's flows and webhooks, so a failed backup reaches someone (``backup.completed`` / ``backup.failed``)."""
    name = "backup.completed" if snapshot.status == "complete" else "backup.failed"
    payload = {
        "snapshot_id": snapshot.id,
        "name": snapshot.name,
        "trigger": snapshot.trigger,
        "parts": snapshot.include,
        "size_bytes": snapshot.size_bytes,
        "error": snapshot.error,
    }
    try:
        await platform.emit_event(snapshot.env, name, payload)
    except Exception as exc:  # an event nobody hears must never fail the backup
        log.warning("could not announce %s for %s: %s", name, snapshot.env, exc)


async def _raw(platform: Platform, snapshot: BackupSnapshot) -> bytes:
    if snapshot.status != "complete":
        raise SnapshotError(f"this snapshot is {snapshot.status}, there is nothing stored")
    driver = await _driver(platform, snapshot.env)
    try:
        raw = b"".join([chunk async for chunk in driver.read(snapshot.storage_key)])
    except Exception as exc:
        raise SnapshotError(f"the stored file could not be read: {exc}") from exc
    if hashlib.sha256(raw).hexdigest() != snapshot.checksum:
        raise SnapshotError(
            "the stored file does not match its checksum: it was changed or is damaged"
        )
    return raw


async def read(platform: Platform, snapshot: BackupSnapshot) -> dict[str, Any]:
    raw = await _raw(platform, snapshot)
    try:
        document = json.loads(gzip.decompress(raw))
        backups.verify(document)
    except (OSError, ValueError, backups.BackupError) as exc:
        raise SnapshotError(f"the snapshot cannot be used: {exc}") from exc
    return document


async def verify(platform: Platform, snapshot: BackupSnapshot) -> dict[str, Any]:
    """Check it and keep the answer on the snapshot: when, and whether it was whole."""
    verdict = await check(platform, snapshot)
    snapshot.verified_at = datetime.now(UTC)
    snapshot.verified_ok = bool(verdict["ok"])
    snapshot.verify_error = None if verdict["ok"] else str(verdict.get("error", ""))[:500]
    await snapshot.save(update_fields=["verified_at", "verified_ok", "verify_error"])
    return verdict


async def check(platform: Platform, snapshot: BackupSnapshot) -> dict[str, Any]:
    """Read it back and test the checksums, as a restore would."""
    try:
        document = await read(platform, snapshot)
    except SnapshotError as exc:
        return {"ok": False, "error": str(exc)}
    return {
        "ok": True,
        "parts": [p for p in backups.PARTS if p in document],
        "contents": backups.summarise(document),
    }


async def remove(platform: Platform, snapshot: BackupSnapshot) -> None:
    if snapshot.storage_key:
        try:
            await (await _driver(platform, snapshot.env)).delete(snapshot.storage_key)
        except Exception as exc:
            log.warning("could not delete stored snapshot %s: %s", snapshot.id, exc)
    await snapshot.delete()


async def prune(platform: Platform, schedule: BackupSchedule) -> int:
    """Remove scheduled snapshots past ``keep_last`` or ``keep_days``. Pinned ones stay."""
    rows = await BackupSnapshot.filter(env=schedule.env, trigger=PRUNED).order_by("-id")
    cutoff = datetime.now(UTC) - timedelta(days=schedule.keep_days) if schedule.keep_days else None
    removed = 0
    for position, snapshot in enumerate(rows):
        if snapshot.pinned:
            continue
        too_many = bool(schedule.keep_last) and position >= schedule.keep_last
        too_old = cutoff is not None and snapshot.created_at < cutoff
        if too_many or too_old:
            await remove(platform, snapshot)
            removed += 1
    return removed


def latest_slot(schedule: BackupSchedule, now: datetime) -> datetime:
    """The most recent moment the schedule says a snapshot should have been taken."""
    slot = now.replace(minute=0, second=0, microsecond=0)
    if schedule.frequency == "hourly":
        return slot
    slot = slot.replace(hour=schedule.hour)
    if schedule.frequency == "weekly":
        slot -= timedelta(days=(slot.weekday() - schedule.weekday) % 7)
    if slot > now:
        slot -= timedelta(days=7 if schedule.frequency == "weekly" else 1)
    return slot


def is_due(schedule: BackupSchedule, now: datetime) -> bool:
    if not schedule.enabled:
        return False
    last = schedule.last_run_at
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    return last is None or last < latest_slot(schedule, now)


async def run_due(platform: Platform) -> int:
    """Take the snapshots whose time has come, then apply retention."""
    now = datetime.now(UTC)
    taken = 0
    for schedule in await BackupSchedule.filter(enabled=True):
        if not is_due(schedule, now):
            continue
        snapshot = await take(
            platform, schedule.env, include=schedule.include or None, trigger="scheduled"
        )
        schedule.last_run_at = now
        schedule.last_status = snapshot.status
        await schedule.save(update_fields=["last_run_at", "last_status"])
        await prune(platform, schedule)
        taken += 1
    return taken


def next_slot(schedule: BackupSchedule, now: datetime) -> datetime | None:
    """When the schedule will next take a snapshot, or ``None`` when it is off."""
    if not schedule.enabled:
        return None
    return latest_slot(schedule, now) + INTERVALS[schedule.frequency]


def health(
    schedule: BackupSchedule | None, rows: list[BackupSnapshot], now: datetime
) -> dict[str, Any]:
    """One honest reading of whether this environment can be restored: what to look at, and the plain sentence that says it.

    ``status`` is ``none`` (nothing saved, no schedule), ``ok``, ``off`` (saved, but nothing is taking more), ``overdue`` (a
    schedule that has not produced a snapshot when it should have), ``failing`` (the last scheduled run failed) or ``damaged``
    (the newest snapshot did not read back whole).
    """
    good = [row for row in rows if row.status == "complete"]
    newest = good[0] if good else None
    failed = [row for row in rows[:5] if row.status == "failed"]
    enabled = bool(schedule and schedule.enabled)

    def aware(moment: datetime) -> datetime:
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)

    age = (now - aware(newest.created_at)).total_seconds() if newest else None
    result: dict[str, Any] = {
        "last_good_at": aware(newest.created_at).isoformat() if newest else None,
        "last_good_id": newest.id if newest else None,
        "age_seconds": int(age) if age is not None else None,
        "next_at": (next_slot(schedule, now).isoformat() if enabled and schedule else None),
        "recent_failures": len(failed),
        "unverified": sum(1 for row in good if row.verified_at is None),
    }
    if newest is None and not enabled:
        return {
            **result,
            "status": "none",
            "message": "Nothing is saved yet, and no schedule is on.",
        }
    if newest is not None and newest.verified_ok is False:
        return {
            **result,
            "status": "damaged",
            "message": "The newest backup did not read back whole. Take another before you rely on it.",
        }
    if enabled and schedule and schedule.last_status == "failed":
        return {
            **result,
            "status": "failing",
            "message": "The last automatic backup failed"
            + (f": {failed[0].error}" if failed and failed[0].error else "."),
        }
    if enabled and schedule:
        limit = INTERVALS[schedule.frequency] * OVERDUE_AFTER + timedelta(hours=1)
        if newest is None or now - aware(newest.created_at) > limit:
            return {
                **result,
                "status": "overdue",
                "message": "Automatic backups are on, but none has been saved when it should have been.",
            }
        return {**result, "status": "ok", "message": "Backups are being taken on schedule."}
    return {
        **result,
        "status": "off",
        "message": "The last backup was taken by hand, and nothing is taking more.",
    }
