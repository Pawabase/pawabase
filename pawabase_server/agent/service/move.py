"""Move a project to another database: copy everything in it, check the copy, then point the project at it.

Cloud uses this to move a shared project onto a dedicated server of its own. In order:

1. the new database must answer;
2. every environment of the project is put in maintenance (the gateway answers "back in a few minutes", secret keys too), and the move
   waits for the gateways' caches to see that, so nothing is written to the old database once the copy starts;
3. ``pg_dump`` of the old database is piped into ``pg_restore`` on the new one (custom format, no owners or grants: the new database
   has its own role);
4. every table's row count is compared between the two; any difference stops the move;
5. the project is bound to the new database (a rebind: the same data, so environments simply read it from now) and maintenance is lifted.

Any failure leaves the project on its old database and lifts maintenance: nothing is lost, and the move can be tried again. The old
database is not touched; Cloud removes it once the move has answered.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import ssl
import tempfile
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pawabase_server.data.source import DataSource, DataSourceError
from pawabase_server.db.models import Environment, ProjectDatabaseBinding
from pawabase_server.projects import refs
from pawabase_server.projects.manager import ProjectError, ProjectManager

logger = logging.getLogger("pawabase.agent.move")

#: Seconds to wait after maintenance is switched on, for every gateway to see it (their key and settings caches live about a minute).
SETTLE_SECONDS = 65
#: Longest a copy may run before the move gives up (and the project goes back to its old database): the project is in maintenance
#: meanwhile, so a database that stops answering must not hold it there for long.
COPY_TIMEOUT = 45 * 60
#: What the Postgres tools are given so a database that stops answering fails the copy instead of hanging it (seen 2026-12-08: a new
#: managed database took connections, then hung pg_restore for 19 minutes with the project in maintenance).
TOOL_ENV = {
    "PGCONNECT_TIMEOUT": "20",
    "PGOPTIONS": "-c statement_timeout=900000 -c lock_timeout=30000 -c idle_in_transaction_session_timeout=300000",
}
KEEPALIVES = {"keepalives": "1", "keepalives_idle": "30", "keepalives_interval": "10", "keepalives_count": "3"}
MAINTENANCE = {"enabled": True, "message": "This project is moving to a dedicated server. It will be back in a few minutes.",
               "retry_after": 120, "allow_secret_keys": False}
#: What a paused project's environments answer while it has no database (``release_database``); lifted when it gets one again.
PAUSED = {"enabled": True, "message": "This project is paused. Its owner can restart it from the Pawabase dashboard.",
          "retry_after": 3600, "allow_secret_keys": False, "paused": True}
#: Projects being moved by this agent now: a second request for one of them is turned away instead of copying over the first.
_moving: set[str] = set()


class MoveError(RuntimeError):
    def __init__(self, message: str, code: str = "move_failed") -> None:
        super().__init__(message)
        self.code = code


def tool_url(url: str, workdir: str) -> str:
    """The address as the Postgres client tools take it: ``sslmode`` instead of Pawabase's ``ssl``, a pinned certificate (``ssl_ca``)
    written to a file they can read, and the system's authorities for ``verify-full`` (libpq 16's ``sslrootcert=system``)."""
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.pop("schema", None)
    mode = query.pop("sslmode", None) or {"true": "require", "1": "require", "false": "disable", "0": "disable"}.get(
        query.get("ssl", ""), query.get("ssl", "")
    )
    query.pop("ssl", None)
    pinned = query.pop("ssl_ca", None)
    if pinned:
        der = base64.urlsafe_b64decode(pinned + "=" * (-len(pinned) % 4))
        path = os.path.join(workdir, f"ca-{len(os.listdir(workdir))}.pem")
        with open(path, "w") as handle:
            handle.write(ssl.DER_cert_to_PEM_cert(der))
        query["sslrootcert"] = path
        mode = "verify-ca"
    elif mode in ("verify-full", "verify-ca"):
        query["sslrootcert"] = "system"
    if mode:
        query["sslmode"] = mode
    for key, value in KEEPALIVES.items():  # a connection that goes quiet is noticed in about a minute
        query.setdefault(key, value)
    return urlunsplit(("postgresql", parts.netloc, parts.path, urlencode(query), ""))


async def _counts(address: str) -> dict[str, int]:
    """Every user table's row count, by ``schema.table``."""
    source = DataSource(address, alias=f"count-{time.monotonic_ns() % 1_000_000}")
    try:
        await source.connect()
        tables = await source.fetch(
            "SELECT table_schema AS s, table_name AS t FROM information_schema.tables WHERE table_type = 'BASE TABLE' "
            "AND table_schema NOT IN ('pg_catalog', 'information_schema') AND table_schema NOT LIKE 'pg_%'"
        )
        counts: dict[str, int] = {}
        for row in tables:
            name = f'"{row["s"].replace(chr(34), chr(34) * 2)}"."{row["t"].replace(chr(34), chr(34) * 2)}"'
            counts[f"{row['s']}.{row['t']}"] = int((await source.fetch(f"SELECT count(*) AS n FROM {name}"))[0]["n"])
        return counts
    finally:
        await source.close()


async def copy(source_url: str, target_url: str) -> str:
    """pg_dump of the source into pg_restore on the target. Answers pg_restore's warnings (objects it could not make as this role,
    such as an extension already there); raises when either tool fails outright."""
    with tempfile.TemporaryDirectory(prefix="pawabase-move-") as workdir:
        source, target = tool_url(source_url, workdir), tool_url(target_url, workdir)
        env = {**os.environ, **TOOL_ENV}
        dump = await asyncio.create_subprocess_exec(
            "pg_dump", "--format=custom", "--no-owner", "--no-privileges", f"--dbname={source}",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
        )
        restore = await asyncio.create_subprocess_exec(
            # --clean: a copy an earlier attempt left half made is replaced, so a move can always be tried again
            "pg_restore", "--clean", "--if-exists", "--no-owner", "--no-privileges", f"--dbname={target}",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, env=env,
        )

        async def pump() -> None:
            assert dump.stdout is not None and restore.stdin is not None
            while chunk := await dump.stdout.read(1 << 16):
                restore.stdin.write(chunk)
                await restore.stdin.drain()
            restore.stdin.close()

        try:
            _, dump_err, restore_err = await asyncio.wait_for(
                asyncio.gather(pump(), dump.stderr.read(), restore.stderr.read()), timeout=COPY_TIMEOUT  # type: ignore[union-attr]
            )
            await asyncio.wait_for(asyncio.gather(dump.wait(), restore.wait()), timeout=60)
        except TimeoutError as exc:
            for proc in (dump, restore):
                if proc.returncode is None:
                    proc.kill()
            raise MoveError("the copy took too long", "timeout") from exc
        if dump.returncode != 0:
            raise MoveError(f"pg_dump failed: {dump_err.decode(errors='replace').strip()[-400:]}")
        if restore.returncode not in (0, 1):  # 1: it went on past errors it reported (checked below by counting rows)
            raise MoveError(f"pg_restore failed: {restore_err.decode(errors='replace').strip()[-400:]}")
        return restore_err.decode(errors="replace").strip()[-2000:]


async def _set_maintenance(project_id: str, on: bool, kept: dict[str, Any]) -> dict[str, Any]:
    """Maintenance on every environment of the project (on), or each one's own setting put back (off). Answers what was there before."""
    before: dict[str, Any] = {}
    for env in await Environment.filter(project_id=project_id):
        settings = dict(env.settings or {})
        before[env.name] = settings.get("maintenance")
        if on:
            settings["maintenance"] = MAINTENANCE
        elif kept.get(env.name) is None:
            settings.pop("maintenance", None)
        else:
            settings["maintenance"] = kept[env.name]
        env.settings = settings
        await env.save(update_fields=["settings"])
    return before


async def move_database(manager: ProjectManager, ref: str, url: str) -> dict[str, Any]:
    """Copy the project's database to *url*, check it, and bind the project to it. See the module's notes."""
    project = await manager.find(ref)
    binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
    if binding is None:
        raise ProjectError("the project has no database to move", "not_bound")
    source = refs.resolve_ref(manager.box, binding.connection_ref)
    if source == url:
        return {"moved": False, "unchanged": True}
    if project.id in _moving:
        raise ProjectError("the project is being moved already", "busy")
    problem = await manager.probe(url)
    if problem:
        raise ProjectError(f"the new database cannot be used: {problem}", "unreachable")
    started = time.monotonic()
    _moving.add(project.id)
    kept = await _set_maintenance(project.id, True, {})
    try:
        await manager._invalidate(project)  # noqa: SLF001 - the manager's own way to make servers re-read the environments
        await asyncio.sleep(SETTLE_SECONDS)
        warnings = await copy(source, url)
        before, after = await _counts(source), await _counts(url)
        missing = {name: (n, after.get(name)) for name, n in before.items() if after.get(name) != n}
        if missing:
            shown = ", ".join(f"{name} {old}→{new}" for name, (old, new) in list(missing.items())[:5])
            raise MoveError(f"the copy does not match the original ({len(missing)} tables differ: {shown})", "mismatch")
        bound = await manager.bind_database(project.id, url=url, mode="external", rebind=True)
    except (MoveError, DataSourceError, OSError) as error:
        logger.error("moving %s failed: %s", project.id, error)
        raise ProjectError(f"the project stays on its database: {error}", getattr(error, "code", "move_failed")) from error
    finally:
        _moving.discard(project.id)
        await _set_maintenance(project.id, False, kept)
        await manager._invalidate(project)  # noqa: SLF001
    logger.info("moved %s in %.0fs (%d tables)", project.id, time.monotonic() - started, len(before))
    return {"moved": True, "tables": len(before), "rows": sum(before.values()), "seconds": round(time.monotonic() - started),
            "warnings": warnings[-500:] if warnings else "", "database": bound}


async def release_database(manager: ProjectManager, drop, names: dict[str, str], ref: str, *, check: bool = False) -> dict[str, Any]:
    """Free an empty project database: when it has no tables, drop it (and its role, when this plane made it), unbind the project and
    pause it (every environment answers "paused" instead of falling back to the plane's own database). The project gets a database again
    when it is next created with one (``create_external`` binds it and lifts the pause). A database with any table is refused: nothing
    with data is ever dropped. *check* only reports what it would do."""
    project = await manager.find(ref)
    binding = await ProjectDatabaseBinding.get_or_none(project_id=project.id)
    if binding is None:
        if not check:
            await _pause(project)
            await manager._invalidate(project)  # noqa: SLF001
        return {"released": False, "unbound": True, "tables": 0}
    address = refs.resolve_ref(manager.box, binding.connection_ref)
    counts = await _counts(address)
    if counts:
        raise ProjectError(f"the database has {len(counts)} tables ({sum(counts.values())} rows): it is kept", "not_empty")
    if check:
        return {"released": False, "empty": True, "tables": 0, "managed": binding.mode == "managed"}
    await _pause(project)
    await ProjectDatabaseBinding.filter(project_id=project.id).delete()
    if binding.mode == "managed":  # made by this plane: its database and role go (an outside one is its owner's to remove)
        await drop(role=names["role"], database=names["database"])
    project.details = {**(project.details or {}), "database": "external"}  # its next database is its own, elsewhere
    await project.save()
    await manager._invalidate(project)  # noqa: SLF001
    logger.info("released the empty database of %s", project.id)
    return {"released": True, "tables": 0, "database": names["database"] if binding.mode == "managed" else None}


async def _pause(project: Any) -> None:
    for env in await Environment.filter(project_id=project.id):
        settings = dict(env.settings or {})
        settings["maintenance"] = PAUSED
        env.settings = settings
        await env.save(update_fields=["settings"])


async def unpause(project_id: str) -> None:
    """Lift the pause ``release_database`` put on the project's environments (any other maintenance is left as it is)."""
    for env in await Environment.filter(project_id=project_id):
        settings = dict(env.settings or {})
        if (settings.get("maintenance") or {}).get("paused"):
            settings.pop("maintenance", None)
            env.settings = settings
            await env.save(update_fields=["settings"])
