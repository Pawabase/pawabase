"""``pawabase-server plane …``: moving a plane's data without stopping it.

Credentials are read from the environment, never from the command line (where they would end up in shell history and process lists):

    PLANE_FROM_ADMIN_URL   a superuser on the old Postgres, reached directly (default: PAWABASE_AGENT_ADMIN_DATABASE_URL)
    PLANE_TO_ADMIN_URL     a superuser on the new Postgres, reached directly
    PLANE_REACH_URL        how the new Postgres reaches the old one, when that differs from PLANE_FROM_ADMIN_URL (a private address)
    PLANE_TO_APP_URL       a project move: the address its environments will use (default: its own user, on the new host)
    PLANE_TO_S3_ENDPOINT, PLANE_TO_S3_ACCESS_KEY, PLANE_TO_S3_SECRET_KEY [, PLANE_TO_S3_REGION, PLANE_TO_S3_PATH_STYLE,
    PLANE_TO_S3_PUBLIC_ENDPOINT]   the new S3 server; the old one is the plane's own storage settings, or PLANE_FROM_S3_* (the same
                                   names) once the plane has switched

    plane inventory                            what the plane uses now: databases, project bindings, buckets
    plane db check|start|status|ready|refresh|verify|sequences|finish|stop [--databases a,b] [--drop-target]
    plane db env [--old-host H --new-host H] [--port OLD:NEW] < .env > .env.new   (hosts default to those of the two admin URLs)
    plane db rebind [--old-host H --new-host H] [--port OLD:NEW]
    plane storage check|sync|verify [--buckets a,b] [--dry-run]
    plane storage env < .env > .env.new
    plane project where|start|status|verify|switch|stop REF
    plane project new NAME [--slug S]          a new project with its own database (PLANE_TO_APP_URL)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from pawabase_server.plane import database as db
from pawabase_server.plane import projects as project_moves
from pawabase_server.plane import rewire
from pawabase_server.plane import storage as files
from pawabase_server.plane.pg import Address, MoveError
from pawabase_server.settings import Settings


def say(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


def need(name: str, fallback: str = "") -> str:
    value = os.environ.get(name) or (os.environ.get(fallback) if fallback else "")
    if not value:
        raise MoveError(
            f"set {name} (in the environment or the file you pass with MOVE_ENV); it is never taken from the command line"
        )
    return value


def maybe(name: str) -> Address | None:
    value = os.environ.get(name)
    return Address(value) if value else None


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        prog="pawabase-server plane", description="Move a plane's data without stopping it."
    )
    root.add_argument("--json", action="store_true", help="print JSON")
    sub = root.add_subparsers(dest="group", required=True)
    sub.add_parser("inventory", help="what the plane uses now")

    dbp = sub.add_parser("db", help="move the plane's Postgres databases")
    dbp.add_argument(
        "action",
        choices=[
            "check",
            "start",
            "status",
            "ready",
            "refresh",
            "verify",
            "sequences",
            "finish",
            "stop",
            "env",
            "rebind",
        ],
    )
    dbp.add_argument(
        "--databases", help="comma-separated (default: every database on the old server)"
    )
    dbp.add_argument(
        "--drop-target",
        action="store_true",
        help="stop: also drop the copies on the new server (abandon the move)",
    )
    dbp.add_argument("--old-host")
    dbp.add_argument("--new-host")
    dbp.add_argument(
        "--port",
        action="append",
        default=[],
        help="env/rebind: OLD:NEW, a port that changes too (repeatable)",
    )
    dbp.add_argument(
        "--timeout", type=float, default=600.0, help="finish: seconds to wait for the last changes"
    )

    sp = sub.add_parser("storage", help="move the plane's files to another S3 server")
    sp.add_argument("action", choices=["check", "sync", "verify", "env"])
    sp.add_argument("--buckets", help="comma-separated (default: every bucket)")
    sp.add_argument("--dry-run", action="store_true")
    sp.add_argument("--workers", type=int, default=8)

    pp = sub.add_parser("project", help="give a project its own database, or move it")
    pp.add_argument(
        "action", choices=["where", "start", "status", "verify", "switch", "stop", "new"]
    )
    pp.add_argument("ref", help="the project's slug or id (new: its name)")
    pp.add_argument("--slug", help="new: the project's slug")
    pp.add_argument("--drop-target", action="store_true")
    pp.add_argument("--timeout", type=float, default=600.0)
    return root


def _hosts(args: argparse.Namespace) -> tuple[str, str]:
    """The old and new database host: given, or those of PLANE_FROM_ADMIN_URL and PLANE_TO_ADMIN_URL."""
    old = (
        args.old_host
        or Address(need("PLANE_FROM_ADMIN_URL", "PAWABASE_AGENT_ADMIN_DATABASE_URL")).host
    )
    new = args.new_host or Address(need("PLANE_TO_ADMIN_URL")).host
    if old == new:
        raise MoveError(f"the old and new host are both {old}; give --old-host and --new-host")
    return old, new


def _ports(values: list[str]) -> dict[int, int]:
    out = {}
    for value in values:
        old, _, new = value.partition(":")
        if not (old.isdigit() and new.isdigit()):
            raise MoveError(f"--port is OLD:NEW, got {value!r}")
        out[int(old)] = int(new)
    return out


async def _plane_move(args: argparse.Namespace) -> db.Move:
    source = Address(need("PLANE_FROM_ADMIN_URL", "PAWABASE_AGENT_ADMIN_DATABASE_URL"))
    target = Address(need("PLANE_TO_ADMIN_URL"))
    if args.databases:
        databases = [d.strip() for d in args.databases.split(",") if d.strip()]
    else:
        from pawabase_server.plane.pg import facts

        databases = (await facts(source))["databases"]
    return db.Move(
        source=source, target=target, databases=databases, reach=maybe("PLANE_REACH_URL")
    )


def _storage(settings: Settings) -> tuple[files.Server, files.Server]:
    """The old S3 server (PLANE_FROM_S3_*, else the plane's own storage settings) and the new one (PLANE_TO_S3_*). After a switch the
    plane's own settings are the new server, so the last sync names the old one with PLANE_FROM_S3_*."""
    if os.environ.get("PLANE_FROM_S3_ENDPOINT"):
        old = files.Server(
            need("PLANE_FROM_S3_ENDPOINT"),
            need("PLANE_FROM_S3_ACCESS_KEY"),
            need("PLANE_FROM_S3_SECRET_KEY"),
            os.environ.get("PLANE_FROM_S3_REGION") or "us-east-1",
            (os.environ.get("PLANE_FROM_S3_PATH_STYLE") or "true").lower() in ("1", "true", "yes"),
        )
    elif settings.storage_endpoint:
        old = files.Server(
            settings.storage_endpoint,
            settings.storage_access_key,
            settings.storage_secret_key,
            settings.storage_region,
            settings.storage_path_style,
        )
    else:
        raise MoveError("this plane's storage is not S3 (PAWABASE_STORAGE_ENDPOINT is empty)")
    new = files.Server(
        need("PLANE_TO_S3_ENDPOINT"),
        need("PLANE_TO_S3_ACCESS_KEY"),
        need("PLANE_TO_S3_SECRET_KEY"),
        os.environ.get("PLANE_TO_S3_REGION") or "us-east-1",
        (os.environ.get("PLANE_TO_S3_PATH_STYLE") or "true").lower() in ("1", "true", "yes"),
    )
    if (old.endpoint.rstrip("/"), old.access_key) == (new.endpoint.rstrip("/"), new.access_key):
        raise MoveError(
            "the old and new storage are the same server; after a switch, name the old one with PLANE_FROM_S3_*"
        )
    return old, new


def _print(args: argparse.Namespace, value: Any, text: str = "") -> None:
    if args.json or not text:
        print(json.dumps(value, indent=2, default=str))
    else:
        print(text)


def _status_text(rows: list[dict[str, Any]]) -> str:
    lines = []
    for r in rows:
        if r.get("state") == "not started":
            lines.append(f"{r['database']:28} not started")
            continue
        behind = r.get("behind_bytes")
        line = (
            f"{r['database']:28} {r['state']:10} tables {r['ready']}/{r['tables']}  "
            f"behind {behind if behind is not None else '?'} bytes  {'connected' if r.get('connected') else 'NOT CONNECTED'}"
        )
        if r.get("new_tables") or r.get("new_columns"):
            line += f"  (new since start: {len(r['new_tables'])} table(s), {len(r['new_columns'])} column(s): run refresh)"
        lines.append(line)
    return "\n".join(lines)


def _verify_text(rows: list[dict[str, Any]]) -> str:
    lines = []
    for r in rows:
        if r["differ"]:
            lines.append(f"{r['database']}: {len(r['differ'])} table(s) DIFFER")
            for table, (old, new) in list(r["differ"].items())[:20]:
                lines.append(f"  {table}: old {old}, new {new}")
        else:
            lines.append(f"{r['database']}: {r['tables']} tables, {r['rows']} rows, identical")
    return "\n".join(lines)


async def run(argv: list[str], settings: Settings) -> int:
    args = parser().parse_args(argv)
    try:
        return await _run(args, settings)
    except MoveError as exc:
        say(f"error: {exc}")
        return 1


async def _run(args: argparse.Namespace, settings: Settings) -> int:
    if args.group == "db":
        if args.action == "env":
            old_host, new_host = _hosts(args)
            text, changed = rewire.database_env(
                sys.stdin.read(), old_host, new_host, _ports(args.port)
            )

            sys.stdout.write(text)
            say(f"changed: {', '.join(changed) or 'nothing'}")
            return 0
        if args.action == "rebind":
            old_host, new_host = _hosts(args)
            from pawabase_server.db.database import database
            from pawabase_server.projects.manager import ProjectManager

            async with database(settings):
                changed = await rewire.rebind_projects(
                    ProjectManager(settings), old_host, new_host, _ports(args.port)
                )
            _print(
                args,
                changed,
                f"projects pointed at {new_host}: {', '.join(changed) or 'none stored a sealed address there'}",
            )
            return 0
        move = await _plane_move(args)
        if args.action == "check":
            checked = await db.preflight(move)
            text = "\n".join(
                [f"old: Postgres {checked['old']['version']}, wal_level {checked['old']['wal_level']}, databases: {', '.join(move.databases)}",
                 f"new: Postgres {checked['new']['version']}, pgvector {'yes' if checked['new']['vector'] else 'no'}"]
                + ([f"PROBLEM: {p}" for p in checked["problems"]] or ["ready to start"])
            )  # fmt: skip
            _print(args, checked, text)
            return 1 if checked["problems"] else 0
        if args.action == "start":
            await db.start(move, say)
            _print(args, await db.status(move), _status_text(await db.status(move)))
            return 0
        if args.action == "status":
            rows = await db.status(move)
            _print(args, rows, _status_text(rows))
            return 0
        if args.action == "ready":
            rows = await db.status(move)
            limit = 1024 * 1024
            late = [
                r
                for r in rows
                if r.get("state") != "following"
                or (r.get("behind_bytes") or 0) > limit
                or r.get("new_tables")
                or r.get("new_columns")
            ]
            _print(
                args,
                rows,
                _status_text(rows)
                + (
                    "\nready to switch"
                    if not late
                    else f"\nNOT ready: {', '.join(r['database'] for r in late)}"
                ),
            )
            return 1 if late else 0
        if args.action == "refresh":
            await db.refresh(move, say)
            return 0
        if args.action == "verify":
            rows = await db.verify(move)
            _print(args, rows, _verify_text(rows))
            return 1 if any(r["differ"] for r in rows) else 0
        if args.action == "sequences":
            await db.sync_sequences(move, say)
            return 0
        if args.action == "finish":
            await db.finish(move, say, timeout=args.timeout)
            say(
                "finished: the new server no longer follows the old one; the old databases are untouched"
            )
            return 0
        if args.action == "stop":
            await db.stop(move, say, drop_target=args.drop_target)
            return 0

    if args.group == "storage":
        if args.action == "env":
            values = {
                "endpoint": need("PLANE_TO_S3_ENDPOINT"),
                "access_key": need("PLANE_TO_S3_ACCESS_KEY"),
                "secret_key": need("PLANE_TO_S3_SECRET_KEY"),
                "region": os.environ.get("PLANE_TO_S3_REGION", ""),
                "path_style": os.environ.get("PLANE_TO_S3_PATH_STYLE", ""),
                "public_endpoint": os.environ.get("PLANE_TO_S3_PUBLIC_ENDPOINT", ""),
            }
            text, changed = rewire.storage_env(sys.stdin.read(), values)
            sys.stdout.write(text)
            say(f"changed: {', '.join(changed) or 'nothing'}")
            return 0
        old, new = _storage(settings)
        only = [b.strip() for b in (args.buckets or "").split(",") if b.strip()] or None
        if args.action == "check":
            names = await files.buckets(old)
            await files.buckets(new)
            _print(
                args,
                {"old": old.shown(), "new": new.shown(), "buckets": names},
                f"both servers answer; {len(names)} bucket(s) to move: {', '.join(names)}",
            )
            return 0
        if args.action == "sync":
            report = await files.sync(
                old, new, say, only=only, workers=args.workers, dry_run=args.dry_run
            )
            _print(args, report, "synced" if not args.dry_run else "dry run: nothing was written")
            return 1 if any(r["failed"] for r in report.values()) else 0
        if args.action == "verify":
            report = await files.verify(old, new, only=only)
            lines = []
            for name, r in report.items():
                ok = not r["missing"] and not r["different"]
                lines.append(
                    f"{name}: old {r['objects']} object(s) / {files._size(r['bytes'])}, new {r['new_objects']} / {files._size(r['new_bytes'])}"
                    + ("  identical" if ok and not r["only_new"] else "")
                    + (f"  MISSING {len(r['missing'])}" if r["missing"] else "")
                    + (f"  DIFFERENT {len(r['different'])}" if r["different"] else "")
                    + (f"  ({len(r['only_new'])} only on the new server)" if r["only_new"] else "")
                )
            _print(args, report, "\n".join(lines))
            return 1 if any(r["missing"] or r["different"] for r in report.values()) else 0

    if args.group == "inventory":
        return await _inventory(args, settings)

    if args.group == "project":
        return await _project(args, settings)
    return 64


async def _inventory(args: argparse.Namespace, settings: Settings) -> int:
    from pawabase_server.db.database import database
    from pawabase_server.db.models import Project, ProjectDatabaseBinding
    from pawabase_server.projects import refs
    from pawabase_server.projects.manager import ProjectManager

    out: dict[str, Any] = {
        "control_database": Address(settings.database_url).shown(),
        "default_data": Address(settings.default_data_url).shown(),
        "projects": [],
        "storage": {"endpoint": settings.storage_endpoint or f"local:{settings.storage_root}"},
    }
    async with database(settings):
        manager = ProjectManager(settings)
        for project in await Project.all().order_by("created_at"):
            binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
            if binding is None:
                where = "the plane's shared database"
            else:
                try:
                    where = Address(refs.resolve_ref(manager.box, binding.connection_ref)).shown()
                except refs.RefError as exc:
                    where = f"unreadable: {exc}"
                where += (
                    " ("
                    + ("variable" if binding.connection_ref.startswith("env:") else "stored")
                    + ")"
                )
            out["projects"].append({"project": project.slug, "database": where})
    if settings.storage_endpoint:
        old = files.Server(
            settings.storage_endpoint,
            settings.storage_access_key,
            settings.storage_secret_key,
            settings.storage_region,
            settings.storage_path_style,
        )
        try:
            out["storage"]["buckets"] = await files.buckets(old)
        except MoveError as exc:
            out["storage"]["problem"] = str(exc)
    lines = [
        f"control database: {out['control_database']}",
        f"shared data:      {out['default_data']}",
        "projects:",
    ]
    lines += [f"  {p['project']:24} {p['database']}" for p in out["projects"]]
    lines.append(
        f"storage: {out['storage']['endpoint']}"
        + (
            f", buckets: {', '.join(out['storage'].get('buckets', []))}"
            if out["storage"].get("buckets")
            else ""
        )
    )
    _print(args, out, "\n".join(lines))
    return 0


async def _project(args: argparse.Namespace, settings: Settings) -> int:
    from pawabase_server.db.database import database
    from pawabase_server.projects.manager import ProjectError, ProjectManager

    async with database(settings):
        manager = ProjectManager(settings)
        if args.action == "new":
            url = need("PLANE_TO_APP_URL")
            try:
                project, _ = await manager.create_project(name=args.ref, slug=args.slug)
                slug = project.slug
                bound = await manager.bind_database(slug, url=url)
            except ProjectError as exc:
                raise MoveError(str(exc)) from exc
            _print(
                args,
                bound,
                f"{slug}: a new project with its own database at {Address(url).shown()}",
            )
            return 0
        try:
            info = await project_moves.where(manager, settings, args.ref)
        except ProjectError as exc:
            raise MoveError(str(exc)) from exc
        if args.action == "where":
            view = {
                k: (v.shown() if isinstance(v, Address) else v)
                for k, v in info.items()
                if k not in ("project", "binding")
            }
            _print(
                args,
                view,
                f"{info['project'].slug}: {info['address'].shown()}"
                + (
                    f", schemas {', '.join(info['schemas'])}"
                    if info["schemas"]
                    else " (a database of its own)"
                ),
            )
            return 0
        source = Address(need("PLANE_FROM_ADMIN_URL", "PAWABASE_AGENT_ADMIN_DATABASE_URL"))
        target = Address(need("PLANE_TO_ADMIN_URL"))
        move, app = project_moves.plan(
            info,
            source=source,
            target=target,
            app=maybe("PLANE_TO_APP_URL"),
            reach=maybe("PLANE_REACH_URL"),
        )
        if args.action == "start":
            await db.start(move, say)
            say(f"the project will use {app.shown()} once you switch")
            rows = await db.status(move)
            _print(args, rows, _status_text(rows))
            return 0
        if args.action == "status":
            rows = await db.status(move)
            _print(args, rows, _status_text(rows))
            return 0
        if args.action == "verify":
            rows = await db.verify(move)
            _print(args, rows, _verify_text(rows))
            return 1 if any(r["differ"] for r in rows) else 0
        if args.action == "switch":
            await db.wait_quiet(move, say, quiet=3, timeout=args.timeout)
            await db.sync_sequences(move, say)
            try:
                bound = await manager.bind_database(args.ref, url=app.url, rebind=True)
            except ProjectError as exc:
                raise MoveError(f"could not point the project at {app.shown()}: {exc}") from exc
            say(
                f"{info['project'].slug} now reads {app.shown()} (binding generation {bound['database']['generation'] if bound.get('database') else '?'})"
            )
            await db.finish(move, say, timeout=args.timeout)
            say("finished: the old copy is untouched and no longer followed")
            return 0
        if args.action == "stop":
            await db.stop(move, say, drop_target=args.drop_target)
            return 0
    return 64
