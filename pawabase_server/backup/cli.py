"""``pawabase-server backups …``: the central database backups, from the machine the runtime runs on.

    backups list [--owner SLUG] [--project REF] [--status S] [--limit N]    who owns what, newest first
    backups show ID                                                          one backup, with its manifest
    backups take PROJECT [--note TEXT]                                       back a project up now
    backups verify ID                                                        read it back, open it, read its contents
    backups export ID --to FILE                                              the backup as a plain pg_dump file
    backups restore ID [--dry-run] [--no-safety-backup]                      put the project's database back, in place; logs stay
    backups log PROJECT [--limit N]                                          what happened to its backups
    backups schedule PROJECT [--frequency F --hour H --weekday D --keep-last N --keep-days N --off]
    backups restore-test ID --to DATABASE_URL [--clean]                      restore it into another (empty) database
    backups pin ID | unpin ID | delete ID | prune
    backups check                                                            can the central bucket be written, read and cleaned?

There is no sign-in: reaching this command line means having the installation's configuration, which is the same authority as
running the server.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pawabase_server.backup import central
from pawabase_server.db.database import database
from pawabase_server.projects.manager import ProjectError, ProjectManager
from pawabase_server.settings import Settings


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="pawabase-server backups", add_help=True)
    root.add_argument("--json", action="store_true", help="print JSON")
    sub = root.add_subparsers(dest="cmd", required=True)
    listing = sub.add_parser("list")
    listing.add_argument("--owner", default="")
    listing.add_argument("--project", default="")
    listing.add_argument("--status", default="")
    listing.add_argument("--limit", type=int, default=100)
    take = sub.add_parser("take")
    take.add_argument("project")
    take.add_argument("--note", default="")
    for name in ("show", "verify", "pin", "unpin", "delete"):
        sub.add_parser(name).add_argument("id")
    export = sub.add_parser("export")
    export.add_argument("id")
    export.add_argument("--to", required=True)
    restore = sub.add_parser("restore-test")
    restore.add_argument("id")
    restore.add_argument("--to", required=True, help="the address of an existing, empty database")
    restore.add_argument("--clean", action="store_true", help="replace what is in it")
    inplace = sub.add_parser("restore")
    inplace.add_argument("id")
    inplace.add_argument("--dry-run", action="store_true")
    inplace.add_argument("--no-safety-backup", action="store_true")
    history = sub.add_parser("log")
    history.add_argument("project")
    history.add_argument("--limit", type=int, default=30)
    plan = sub.add_parser("schedule")
    plan.add_argument("project")
    plan.add_argument("--frequency", choices=["hourly", "daily", "weekly"])
    plan.add_argument("--hour", type=int)
    plan.add_argument("--weekday", type=int)
    plan.add_argument("--keep-last", type=int)
    plan.add_argument("--keep-days", type=int)
    plan.add_argument("--off", action="store_true")
    sub.add_parser("prune")
    sub.add_parser("check")
    return root


def size(n: int) -> str:
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{n} B"


def table(rows: list[dict[str, Any]]) -> str:
    """Owner, project, when, size, state, verified, id: one line each, aligned."""
    if not rows:
        return "No backups yet."
    lines = [["OWNER", "PROJECT", "TAKEN (UTC)", "SIZE", "STATUS", "VERIFIED", "ID"]]
    for row in rows:
        taken = (row["taken_at"] or "")[:16].replace("T", " ")
        verified = {"ok": "ok", "failed": "FAILED"}.get(row["verify_status"], "-")
        status = (
            row["status"]
            + ("" if row["encrypted"] or row["status"] != "complete" else " (plain)")
            + (" *" if row["pinned"] else "")
        )
        lines.append(
            [
                row["owner"],
                row["project"],
                taken,
                size(row["stored_bytes"]),
                status,
                verified,
                row["id"],
            ]
        )
    widths = [max(len(line[i]) for line in lines) for i in range(len(lines[0]))]
    return "\n".join(
        "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(line)).rstrip() for line in lines
    )


async def execute(args: argparse.Namespace, settings: Settings) -> Any:
    if args.cmd == "list":
        return await central.listing(
            owner=args.owner, project=args.project, status=args.status, limit=args.limit
        )
    if args.cmd == "take":
        manager = ProjectManager(settings)
        project = await manager.find(args.project)
        return central.view(
            await central.take(settings, project, trigger="manual", note=args.note, manager=manager)
        )
    if args.cmd == "log":
        project = await ProjectManager(settings).find(args.project)
        return await central.log_listing(project.id, limit=args.limit)
    if args.cmd == "schedule":
        project = await ProjectManager(settings).find(args.project)
        current = central.schedule_of(settings, project)
        changes = {
            key: value
            for key, value in {
                "frequency": args.frequency,
                "hour": args.hour,
                "weekday": args.weekday,
                "keep_last": args.keep_last,
                "keep_days": args.keep_days,
            }.items()
            if value is not None
        }
        if changes or args.off:
            current = central.clean_schedule(
                settings, {**current, **changes, "enabled": not args.off}, project
            )
            project.details = {**(project.details or {}), "backup_schedule": current}
            await project.save()
            await central.log(
                project,
                "schedule",
                f"Schedule set: {central.schedule_line(current)}",
                actor="command line",
            )
        return {**current, "line": central.schedule_line(current)}
    if args.cmd == "prune":
        return {"removed": await central.prune(settings)}
    if args.cmd == "check":
        return await check(settings)
    record = await central.find(args.id)
    if args.cmd == "show":
        store = central.driver(settings)
        try:
            manifest = (
                json.loads(b"".join([chunk async for chunk in store.read(record.manifest_key)]))
                if record.manifest_key
                else None
            )
        finally:
            await store.close()
        return {**central.view(record), "manifest": manifest}
    if args.cmd == "verify":
        return await central.verify(settings, record)
    if args.cmd == "export":
        target = await central.export(settings, record, Path(args.to))
        return {
            "written": str(target),
            "bytes": target.stat().st_size,
            "restore_with": f"pg_restore --no-owner --no-privileges --dbname=<database> {target}",
        }
    if args.cmd == "restore":
        return await central.restore(
            settings,
            record,
            dry_run=args.dry_run,
            safety_backup=not args.no_safety_backup,
            actor="command line",
        )
    if args.cmd == "restore-test":
        return {"warnings": await central.restore_to(settings, record, args.to, clean=args.clean)}
    if args.cmd in ("pin", "unpin"):
        record.pinned = args.cmd == "pin"
        await record.save()
        return central.view(record)
    await central.delete(settings, record)
    return {"deleted": record.id}


async def check(settings: Settings) -> dict[str, Any]:
    """Write, read and remove a small object, so a wrong key or a missing bucket is found today, not at the first backup."""
    store = central.driver(settings)
    key = "_check/pawabase-check.txt"
    try:
        await store.write(key, _one(b"pawabase backup check"), content_type="text/plain")
        got = b"".join([chunk async for chunk in store.read(key)])
        await store.delete(key)
    finally:
        await store.close()
    return {
        "bucket": settings.backup_bucket,
        "endpoint": settings.backup_endpoint,
        "ok": got == b"pawabase backup check",
    }


async def _one(data: bytes):
    yield data


async def run(argv: list[str], settings: Settings) -> int:
    as_json = "--json" in argv  # allowed anywhere: before the command, or after it
    try:
        args = parser().parse_args([a for a in argv if a != "--json"])
    except SystemExit as exit_:
        return int(exit_.code or 2)
    async with database(settings):
        try:
            result = await execute(args, settings)
        except (central.BackupError, ProjectError) as error:
            print(f"error: {error}", file=sys.stderr)
            return 1
    if as_json or args.json or not (isinstance(result, list) and (not result or "owner" in result[0])):
        print(json.dumps(result, indent=2, default=str))
    else:
        print(table(result))
    return 0
