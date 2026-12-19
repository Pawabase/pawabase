"""Bringing a set back: into another database (``restore_to``), or in place over the instance's databases (``restore``).

A restore in place puts back everything each dump holds except the history tables (``databases.scope``), which keep every row they have,
and tendo's own database, which holds the list of backups and the log. Tables made since the backup are removed. Each database is one
transaction, so it is restored whole or not at all; first the instance is backed up as it is (a ``before-restore`` set), so a restore can
itself be undone.
"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Any

from tendo.container import Tendo
from tendo.databases import scope, service, tools
from tendo.databases.models import DatabaseBackup
from tendo.databases.tools import BackupError
from tendo.instance import project as projects

_SAFE = re.compile(r"^[A-Za-z0-9_]+$")


def history_tables() -> set[str]:
    return set(scope.HISTORY)


async def _plan(url: str, schemas: list[str], listing: str) -> dict[str, Any]:
    """What a restore would touch in one live database: the history tables it will leave, the objects that belong to them, the links
    from them it must lift for a moment, and the tables made since the backup that it will remove."""
    schemas = [name for name in schemas if _SAFE.match(name)]
    if not schemas:
        return {"keep": set(), "history": [], "links": [], "extra": []}
    wanted = history_tables()
    quoted = ", ".join(f"'{name}'" for name in sorted(wanted))
    in_schemas = ", ".join(f"'{name}'" for name in schemas)
    async with tools.connection(url) as db:
        tables = await db.fetch(
            "SELECT c.oid::bigint AS oid, n.nspname AS s, c.relname AS t FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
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
            names |= {row["n"] for row in await db.fetch(sql)}
        links = await db.fetch(
            "SELECT c.conrelid::regclass::text AS t, c.conname AS n, pg_get_constraintdef(c.oid) AS d FROM pg_constraint c "
            f"WHERE c.contype = 'f' AND c.conrelid IN ({oids}) AND c.confrelid NOT IN ({oids})"
        )
        live = await db.fetch(
            "SELECT n.nspname AS s, c.relname AS t FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            f"WHERE c.relkind IN ('r','p') AND n.nspname IN ({in_schemas}) "
            "AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = c.oid AND d.deptype = 'e')"
        )
    in_dump = tools.tables_in(listing)
    extra = sorted(f"{row['s']}.{row['t']}" for row in live if (row["s"], row["t"]) not in in_dump and row["t"] not in wanted)
    return {"keep": names, "history": sorted(row["t"] for row in tables), "links": [dict(r) for r in links], "extra": extra}


async def restore_to(t: Tendo, record: DatabaseBackup, service_name: str, target_url: str, *, clean: bool = False) -> str:
    """Restore one database of the set into the database at *target_url* (a new, empty one unless ``clean``). Answers pg_restore's warnings."""
    with tempfile.TemporaryDirectory(prefix="pawabase-restore-") as workdir:
        dump = (await service.export(t, record, Path(workdir), [service_name]))[service_name]
        address, env = tools.libpq(target_url, workdir)
        args = ["pg_restore", "--no-owner", "--no-privileges", f"--dbname={address}", str(dump)]
        if clean:
            args[1:1] = ["--clean", "--if-exists"]
        code, _, err = await tools.run(args, env, tools.RESTORE_TIMEOUT)
        if code not in (0, 1):  # 1: it went on past errors it reported (an extension that was already there)
            raise BackupError(f"pg_restore failed: {err.strip()[-400:]}")
        return err.strip()[-1500:]


async def _restore_one(t: Tendo, file: dict[str, Any], dump: Path, workdir: str) -> dict[str, Any]:
    url = tools.on_database(t.settings.database_admin_url, file["database"])
    listing = await tools.contents(dump)
    plan = await _plan(url, file.get("schemas") or [], listing)
    kept, _ = tools.restore_list(listing, plan["keep"])
    (Path(workdir) / "restore.list").write_text(kept)
    address, env = tools.libpq(url, workdir)
    async with tools.connection(url) as db:
        role = await tools.owner(db)
        for link in plan["links"]:
            await db.execute(f'ALTER TABLE {link["t"]} DROP CONSTRAINT IF EXISTS "{link["n"]}"')
        for name in plan["extra"]:
            schema, table = name.split(".", 1)
            await db.execute(f"DROP TABLE IF EXISTS {tools.ident(schema)}.{tools.ident(table)} CASCADE")
        code, _, err = await tools.run(
            [
                "pg_restore", "--clean", "--if-exists", "--single-transaction", "--exit-on-error", "--no-owner", "--no-privileges",
                f"--role={role}", f"--use-list={Path(workdir) / 'restore.list'}", f"--dbname={address}", str(dump),
            ],
            env,
            tools.RESTORE_TIMEOUT,
        )  # fmt: skip
        for link in plan["links"]:
            try:
                await db.execute(f'ALTER TABLE {link["t"]} ADD CONSTRAINT "{link["n"]}" {link["d"]} NOT VALID')
            except Exception:  # noqa: BLE001 - the link is put back where it still holds
                pass
    if code != 0:
        raise BackupError(f"pg_restore of {file['service']} failed, and nothing in it was changed: {err.strip()[-500:]}")
    return {"history_kept": plan["history"], "tables_removed": plan["extra"], "warnings": err.strip()[-400:]}


async def restore(t: Tendo, record: DatabaseBackup, *, actor: str = "system", dry_run: bool = False, safety_backup: bool = True) -> dict[str, Any]:
    """Put the instance's databases back as the set had them, in place, leaving history and tendo's own database as they are.

    ``dry_run`` reports what would change and changes nothing."""
    if record.status != "complete":
        raise BackupError(f"backup {record.id} is {record.status}, not complete")
    if t.busy:
        raise BackupError("a backup or restore is already running")
    files = [file for file in record.files if file["service"] != scope.OWN]
    project = await projects.row(t)
    report: dict[str, Any] = {"backup_id": record.id, "history_kept": [], "tables_removed": [], "dry_run": dry_run, "safety_backup_id": "", "warnings": ""}
    if dry_run:
        for file in files:
            with tempfile.TemporaryDirectory(prefix="pawabase-restore-") as workdir:
                dump = (await service.export(t, record, Path(workdir), [file["service"]]))[file["service"]]
                url = tools.on_database(t.settings.database_admin_url, file["database"])
                plan = await _plan(url, file.get("schemas") or [], await tools.contents(dump))
            report["history_kept"] += [f"{file['service']}.{name}" for name in plan["history"]]
            report["tables_removed"] += [f"{file['service']}.{name}" for name in plan["extra"]]
        return report
    await service.log(
        project, "restore", f"Restore of the backup from {record.started_at:%Y-%m-%d %H:%M} UTC started", backup_id=record.id, actor=actor
    )
    try:
        if safety_backup:
            safety = await service.take(t, trigger="before-restore", note=f"Before restoring {record.id}", actor=actor)
            if safety.status != "complete":
                raise BackupError(f"the safety backup failed, so nothing was restored: {safety.error}")
            report["safety_backup_id"] = safety.id
        if t.busy:
            raise BackupError("a backup or restore is already running")
        t.busy = True
        try:
            warnings = []
            for file in files:  # one at a time: the whole set may not fit on this machine's disk twice
                with tempfile.TemporaryDirectory(prefix="pawabase-restore-") as workdir:
                    dump = (await service.export(t, record, Path(workdir), [file["service"]]))[file["service"]]
                    done = await _restore_one(t, file, dump, workdir)
                report["history_kept"] += [f"{file['service']}.{name}" for name in done["history_kept"]]
                report["tables_removed"] += [f"{file['service']}.{name}" for name in done["tables_removed"]]
                if done["warnings"]:
                    warnings.append(f"{file['service']}: {done['warnings']}")
            report["warnings"] = "\n".join(warnings)[-800:]
        finally:
            t.busy = False
    except Exception as error:
        await service.log(project, "restore", f"Restore failed: {str(error)[:300]}", level="error", backup_id=record.id, actor=actor)
        raise
    await service.log(
        project, "restore", f"Restored the backup from {record.started_at:%Y-%m-%d %H:%M} UTC; history kept", level="ok", backup_id=record.id,
        actor=actor, detail={"safety_backup": report["safety_backup_id"], "history_tables_kept": len(report["history_kept"])},
    )  # fmt: skip
    for environment in await _environments(t):
        await t.events.emit(environment, "database.restored", {"environment": environment, "backup_id": record.id}, actor=actor)
    return report


async def _environments(t: Tendo) -> list[str]:
    try:
        return [e["name"] for e in await t.services.environments()]
    except Exception:  # noqa: BLE001 - kessi may still be starting after its database came back
        return []
