"""A move's lifecycle: read and plan (nothing changes), then run (a job), and again to pick up where it stopped.

``prepare`` connects to the source, reads it, writes it as code and plans the deploy, all without touching the
environment, and keeps the result as an :class:`ImportRun` for a person to look at. ``execute`` (the job) takes a
snapshot of the environment first, so the whole move can be undone, deploys the code, then copies people, rows and files,
saving its progress as it goes. Running it again skips the deploy once it has happened and copies only what is missing.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import UTC, datetime
from typing import Any

from nesto.control.access import get_environment
from nesto.control.code import project as pwa_project
from nesto.control.definitions.client import PlatformApi
from nesto.control.importer import build, transfer
from nesto.control.importer.model import Snapshot, SourceError
from nesto.control.importer.models import ImportRun
from nesto.control.importer.sources import open_source
from nesto.control.services import ServiceError, services_of

logger = logging.getLogger("pawabase.importer")

PARTS = ("definitions", "users", "data", "files", "settings")
#: Seconds between progress saves while a step runs.
SAVE_EVERY = 2.0


class MoveError(Exception):
    """A move that can't go on, with what to do about it."""

    def __init__(self, message: str, *, status: int = 422, code: str = "import_failed") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class Cancelled(Exception):
    """A person stopped the run."""


def _seal(n: Any, value: dict[str, Any], env: str) -> str:
    return n.keys.box.seal(json.dumps({"env": env, "value": value})) if value else ""


def _open(n: Any, sealed: str, env: str) -> dict[str, Any]:
    if not sealed:
        return {}
    held = json.loads(n.keys.box.open(sealed))
    if held.get("env") != env:
        raise MoveError("these keys were sealed for another environment")
    return held["value"]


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
    n: Any, env: str, kind: str, credentials: dict[str, Any], *, actor: str = ""
) -> ImportRun:
    """Read the source and plan the move. Changes nothing in the environment."""
    await get_environment(n, env)
    source = open_source(kind, credentials, env=env)
    try:
        snapshot = await source.inspect()
    finally:
        await source.close()
    earlier = await earlier_moves(env, kind, snapshot.project[:200])
    built = await build.build(n, env, snapshot, earlier)
    report = await pwa_project.plan(n, env, built.files)
    plan = _plan_summary(report)
    plan["errors"] = plan["errors"] or built.errors
    secrets = dict(snapshot.secrets)
    return await ImportRun.create(
        env=env,
        source=kind,
        project=snapshot.project[:200],
        state="ready",
        credentials=_seal(n, credentials, env),
        secrets=_seal(n, secrets, env),
        snapshot=_json_safe(snapshot.to_json()),
        files=built.generated,
        plan=plan,
        actor=actor[:200],
    )


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


async def earlier_moves(
    env: str, source: str, project: str, *, before: str | None = None
) -> build.Earlier:
    """What earlier, deployed moves of the same source project into *env* made."""
    earlier = build.Earlier()
    query = ImportRun.filter(env=env, source=source, project=project, deployed=True)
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
        "env": run.env,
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
    n: Any, run: ImportRun, parts: list[str] | None, *, dispatch: Any
) -> ImportRun:
    """Queue the run (or a re-run of it)."""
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
    await dispatch(run)
    return run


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
    env = run.env
    run.state, run.started_at, run.finished_at = "running", datetime.now(UTC), None
    await run.save(update_fields=["state", "started_at", "finished_at", "updated_at"])
    progress = _Progress(run)
    results: dict[str, Any] = dict(run.results or {})
    source = None
    try:
        credentials = _open(n, run.credentials, env)
        secrets = _open(n, run.secrets, env)
        snapshot = Snapshot.from_json(run.snapshot)
        snapshot.secrets = secrets
        source = open_source(run.source, credentials, env=env)
        title = {"supabase": "Supabase", "appwrite": "Appwrite"}.get(run.source, run.source)

        if not run.backup_snapshot_id:
            try:
                saved = await services_of(n).call(
                    "POST",
                    f"/platform/v1/envs/{env}/snapshots",
                    env=env,
                    json={"name": f"Before moving in from {title}", "note": f"Import {run.id}"},
                )
                if saved.get("status") not in (None, "complete"):
                    raise ServiceError(503, saved.get("error") or saved.get("status"), service="tendo")
                run.backup_snapshot_id = saved["id"]
                await run.save(update_fields=["backup_snapshot_id", "updated_at"])
            except ServiceError as exc:
                raise MoveError(
                    f"a snapshot of the environment couldn't be taken first, so nothing was changed: {exc}"
                ) from exc

        if "definitions" in run.parts and not run.deployed:
            await progress("definitions", {"done": 0, "total": 1})
            earlier = await earlier_moves(env, run.source, run.project, before=run.id)
            built = await build.build(n, env, snapshot, earlier)
            if built.errors:
                raise MoveError(f"the generated code has problems: {built.errors[:3]}")
            try:
                deployed = await pwa_project.deploy(
                    n,
                    env,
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

        people = transfer.People(env)
        if "users" in run.parts:
            results["users"] = await transfer.copy_users(
                n, env, source, snapshot, progress, people
            )
            results["organizations"] = await transfer.copy_organizations(n, env, source, people)
        else:
            # Rows still point at people moved earlier: know who they were without moving them again.
            async for batch in source.users(snapshot):
                people.known.update(record.source_id for record in batch)

        if "data" in run.parts:
            tables = {t.source_name: t for t in snapshot.tables}
            results["data"] = []
            for table in snapshot.tables:
                results["data"].append(
                    await transfer.copy_table(n, env, source, table, tables, people, progress)
                )

        if "files" in run.parts:
            results["files"] = []
            for bucket in snapshot.buckets:
                results["files"].append(
                    await transfer.copy_bucket(n, env, source, bucket, people, progress)
                )

        if "settings" in run.parts and secrets:
            async with PlatformApi(n, env) as api:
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
