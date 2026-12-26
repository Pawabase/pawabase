"""A move's lifecycle: read and plan (nothing changes), then run (in the background), and again to pick up where it stopped.

``prepare`` connects to the source, reads it, writes it as code and plans the deploy, all without touching the
environment, and keeps the result as an :class:`ImportRun` for a person to look at. ``execute`` takes a
snapshot of the environment first, so the whole move can be undone, deploys the code, then copies people, rows and files,
saving its progress as it goes. Running it again skips the deploy once it has happened and copies only what is missing.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from control.control.code import project as pwa_project
from control.control.definitions.client import PlatformApi
from control.control.importer import build, transfer
from control.control.importer.model import Snapshot, SourceError
from control.control.importer.models import ImportRun
from control.control.importer.sources import open_source
from control.control.services import ServiceError, services_of

logger = logging.getLogger("pawabase.importer")

PARTS = ("definitions", "users", "data", "files", "settings")
#: Seconds between progress saves while a step runs.
SAVE_EVERY = 2.0
#: A running move says it is alive this often, in seconds. One that has been silent for four times as long stopped with the process that ran it.
ALIVE_EVERY = 30.0
#: The moves this process is running: kept here so they are not collected while they run.
_running: set[asyncio.Task[Any]] = set()


class MoveError(Exception):
    """A move that can't go on, with what to do about it."""

    def __init__(self, message: str, *, status: int = 422, code: str = "import_failed") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class Cancelled(Exception):
    """A person stopped the run."""


def _seal(n: Any, value: dict[str, Any]) -> str:
    return n.keys.box.seal(json.dumps(value)) if value else ""


def _open(n: Any, sealed: str) -> dict[str, Any]:
    if not sealed:
        return {}
    return json.loads(n.keys.box.open(sealed))


def _plan_summary(report: dict[str, Any]) -> dict[str, Any]:
    changes = [
        {
            "kind": c.get("kind"),
            "key": c.get("key"),
            "action": c.get("action"),
            "destructive": bool(c.get("destructive")),
        }
        for c in report.get("changes") or []
    ]
    return {
        "ok": bool(report.get("ok")),
        "errors": report.get("errors") or [],
        "warnings": report.get("warnings") or [],
        "changes": changes,
        "revision": report.get("revision"),
    }


async def prepare(
    n: Any, kind: str, credentials: dict[str, Any], *, actor: str = ""
) -> ImportRun:
    """Read the source and plan the move. Changes nothing in the environment."""
    source = open_source(kind, credentials)
    try:
        snapshot = await source.inspect()
    finally:
        await source.close()
    earlier = await earlier_moves(kind, snapshot.project[:200])
    built = await build.build(n, snapshot, earlier)
    report = await pwa_project.plan(n, built.files)
    plan = _plan_summary(report)
    plan["errors"] = plan["errors"] or built.errors
    secrets = dict(snapshot.secrets)
    return await ImportRun.create(
        source=kind,
        project=snapshot.project[:200],
        state="ready",
        credentials=_seal(n, credentials),
        secrets=_seal(n, secrets),
        snapshot=_json_safe(snapshot.to_json()),
        files=built.generated,
        plan=plan,
        actor=actor[:200],
    )


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


async def earlier_moves(
    source: str, project: str, *, before: str | None = None
) -> build.Earlier:
    """What earlier, deployed moves of the same source project into this project made."""
    earlier = build.Earlier()
    query = ImportRun.filter(source=source, project=project, deployed=True)
    if before:
        query = query.exclude(id=before)
    for run in await query.order_by("created_at"):
        if run.snapshot:
            snapshot = Snapshot.from_json(run.snapshot)
            earlier.tables.update({t.source_name: t.name for t in snapshot.tables})
            earlier.buckets.update({b.source_name: b.name for b in snapshot.buckets})
        earlier.add_files(run.files or {})
    return earlier


def describe(run: ImportRun, *, full: bool = True) -> dict[str, Any]:
    """A run as the API shows it: never its credentials."""
    snapshot = Snapshot.from_json(run.snapshot) if run.snapshot else None
    out: dict[str, Any] = {
        "id": run.id,
        "source": run.source,
        "project": run.project,
        "state": run.state,
        "summary": snapshot.summary() if snapshot else {},
        "parts": run.parts,
        "progress": run.progress,
        "results": run.results,
        "deployed": run.deployed,
        "backup_snapshot_id": run.backup_snapshot_id,
        "error": run.error,
        "actor": run.actor,
        "can_resume": bool(run.credentials) and run.state in ("failed", "cancelled", "done"),
        "created_at": run.created_at.isoformat() if run.created_at else None,
        "started_at": run.started_at.isoformat() if run.started_at else None,
        "finished_at": run.finished_at.isoformat() if run.finished_at else None,
    }
    if full and snapshot is not None:
        out["findings"] = [f.__dict__ for f in snapshot.findings]
        out["tables"] = [
            {
                "source": t.source_name,
                "name": t.name,
                "rows": t.rows,
                "keys": t.keys,
                "owner_field": t.owner_field,
                "rules": {
                    op: {"exact": r.exact, "source": r.source, "note": r.note}
                    for op, r in t.rules.items()
                },
            }
            for t in snapshot.tables
        ]
        out["buckets"] = [
            {
                "source": b.source_name,
                "name": b.name,
                "files": b.files,
                "bytes": b.bytes,
                "public": b.public,
            }
            for b in snapshot.buckets
        ]
        out["roles"] = snapshot.roles
        out["auth"] = snapshot.auth
        out["files"] = run.files
        out["plan"] = run.plan
    return out


async def start(
    n: Any, run: ImportRun, parts: list[str] | None
) -> ImportRun:
    """Start the run (or a re-run of it) in the background."""
    if run.state in ("queued", "running"):
        raise MoveError("this move is already running", status=409, code="running")
    if not run.credentials:
        raise MoveError(
            "this move's keys were cleared when it finished: start a new one to copy again",
            status=409,
            code="no_credentials",
        )
    wanted = [p for p in (parts or PARTS) if p in PARTS]
    if not wanted:
        raise MoveError(f"choose what to move: {', '.join(PARTS)}")
    if run.state == "ready" and run.plan.get("errors"):
        raise MoveError("the generated code has problems; nothing was changed", code="invalid_code")
    run.parts = wanted
    run.state = "queued"
    run.error = ""
    await run.save(update_fields=["parts", "state", "error", "updated_at"])
    task = asyncio.create_task(_carry(n, run.id))
    _running.add(task)
    task.add_done_callback(_running.discard)
    return run


async def _carry(n: Any, run_id: str) -> None:
    async def alive() -> None:
        while True:
            await asyncio.sleep(ALIVE_EVERY)
            await n.in_db(lambda: ImportRun.filter(id=run_id).update(updated_at=datetime.now(UTC)))

    pulse = asyncio.create_task(alive())
    try:
        await n.in_db(lambda: execute(n, run_id))
    finally:
        pulse.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await pulse


async def settled(run: ImportRun) -> ImportRun:
    """*run* as it really is: one that says it is running but has gone silent stopped with a restart, and can be started again."""
    seen = run.updated_at
    if run.state in ("queued", "running") and seen is not None:
        seen = seen if seen.tzinfo else seen.replace(tzinfo=UTC)
        if seen < datetime.now(UTC) - timedelta(seconds=ALIVE_EVERY * 4):
            run.state, run.error = "failed", "The move was interrupted by a restart. Start it again to copy what is missing."
            await run.save(update_fields=["state", "error", "updated_at"])
    return run


async def finished() -> None:
    """Wait for the moves this process is running."""
    while _running:
        await asyncio.gather(*_running, return_exceptions=True)


class _Progress:
    def __init__(self, run: ImportRun) -> None:
        self.run = run
        self.last = 0.0

    async def __call__(self, step: str, counts: dict[str, Any]) -> None:
        self.run.progress = {**(self.run.progress or {}), step: counts}
        now = time.monotonic()
        if now - self.last >= SAVE_EVERY:
            self.last = now
            await self.run.save(update_fields=["progress", "updated_at"])
            state = await ImportRun.filter(id=self.run.id).values_list("state", flat=True)
            if state and state[0] == "cancelled":
                raise Cancelled()

    async def flush(self) -> None:
        await self.run.save(update_fields=["progress", "updated_at"])


async def execute(n: Any, run_id: str) -> dict[str, Any]:
    """Carry out a queued run. Every step records what it did; a failure stops the run and keeps the credentials, so it
    can be started again."""
    run = await ImportRun.get_or_none(id=run_id)
    if run is None or run.state not in ("queued", "running"):
        return {"skipped": True}
    run.state, run.started_at, run.finished_at = "running", datetime.now(UTC), None
    await run.save(update_fields=["state", "started_at", "finished_at", "updated_at"])
    progress = _Progress(run)
    results: dict[str, Any] = dict(run.results or {})
    source = None
    try:
        credentials = _open(n, run.credentials)
        secrets = _open(n, run.secrets)
        snapshot = Snapshot.from_json(run.snapshot)
        snapshot.secrets = secrets
        source = open_source(run.source, credentials)
        title = {"supabase": "Supabase", "appwrite": "Appwrite"}.get(run.source, run.source)

        # Cloud takes the project's backups now, straight from its database; the import no longer takes one here.

        if "definitions" in run.parts and not run.deployed:
            await progress("definitions", {"done": 0, "total": 1})
            earlier = await earlier_moves(run.source, run.project, before=run.id)
            built = await build.build(n, snapshot, earlier)
            if built.errors:
                raise MoveError(f"the generated code has problems: {built.errors[:3]}")
            try:
                deployed = await pwa_project.deploy(
                    n,
                    built.files,
                    actor=run.actor or "import",
                    note=f"Moved in from {title} ({run.project})",
                    seed=False,
                )
            except pwa_project.DeployError as exc:
                raise MoveError(f"deploying the moved definitions failed: {exc}") from exc
            run.deployed = True
            run.files = built.generated
            run.snapshot = _json_safe(snapshot.to_json())
            results["definitions"] = {"applied": len(deployed.get("applied") or [])}
            await progress("definitions", {"done": 1, "total": 1})
            await run.save(update_fields=["deployed", "files", "snapshot", "updated_at"])
        elif not run.deployed:
            raise MoveError("the definitions aren't deployed yet: include 'definitions'")

        people = transfer.People()
        if "users" in run.parts:
            results["users"] = await transfer.copy_users(
                n, source, snapshot, progress, people
            )
            results["organizations"] = await transfer.copy_organizations(n, source, people)
        else:
            # Rows still point at people moved earlier: know who they were without moving them again.
            async for batch in source.users(snapshot):
                people.known.update(record.source_id for record in batch)

        if "data" in run.parts:
            tables = {t.source_name: t for t in snapshot.tables}
            results["data"] = []
            for table in snapshot.tables:
                results["data"].append(
                    await transfer.copy_table(n, source, table, tables, people, progress)
                )

        if "files" in run.parts:
            results["files"] = []
            for bucket in snapshot.buckets:
                results["files"].append(
                    await transfer.copy_bucket(n, source, bucket, people, progress)
                )

        if "settings" in run.parts and secrets:
            async with PlatformApi(n) as api:
                results["settings"] = {"providers": await transfer.apply_secrets(api, secrets)}

        run.state = "done"
        run.credentials = run.secrets = ""  # the source's keys aren't kept once the move is done
    except Cancelled:
        run.state = "cancelled"
    except (MoveError, SourceError) as exc:
        run.state, run.error = "failed", str(exc)
    except Exception as exc:  # noqa: BLE001 - recorded on the run for the person, and logged in full
        logger.exception("import %s failed", run.id)
        run.state, run.error = "failed", f"{type(exc).__name__}: {exc}"
    finally:
        if source is not None:
            await source.close()
    run.results = _json_safe(results)
    run.finished_at = datetime.now(UTC)
    await progress.flush()
    await run.save()
    return {"run": run.id, "state": run.state}
