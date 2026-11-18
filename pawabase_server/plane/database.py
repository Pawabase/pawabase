"""Moving Postgres databases to another server while they keep serving: logical replication.

1. **start**   copies the roles, then each database's exact shape (``pg_dump --schema-only``: tables, indexes, functions, triggers,
               extensions), publishes its tables on the old server and subscribes to them on the new one. The new server copies every
               row, then follows every change as it happens. The plane keeps running on the old server throughout.
2. **status**  how far each database has got: tables copied, bytes behind, and tables or columns added since (``refresh`` adds them).
3. **switch**  is the caller's: point the plane at the new server (its ``.env``) and redeploy, which swaps without stopping anything.
               Writes that reach the old server meanwhile keep flowing to the new one.
4. **finish**  waits until nothing more arrives, moves sequences past the old server's values, then removes the subscriptions and
               publications. The old databases are left as they were, as a way back.

Logical replication copies rows, not sequences or schema changes: sequences are set at the switch and again at the finish, and
``refresh`` brings over tables and columns made while a move runs. Tables without a primary key are given ``REPLICA IDENTITY FULL`` on
the old server first, or updating them would fail there once they are published.
"""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import asyncpg

from pawabase_server.plane.pg import (
    Address,
    MoveError,
    connect,
    facts,
    ident,
    literal,
    run,
    slot_for,
    tool,
    tool_version,
)

Log = Callable[[str], None]
#: How far past the old server's value each sequence is set on the new one, so ids handed out by both during the switch never clash.
SEQUENCE_MARGIN = 1000


@dataclass
class Move:
    """What moves where.

    Args:
        source: A superuser on the old server, reached directly.
        target: A superuser on the new server, reached directly.
        databases: The databases to move; each keeps its name unless *rename* says otherwise.
        schemas: For a database moved only in part (a project's schemas in a shared database), the schemas to move.
        rename: Old database name -> name on the new server.
        reach: How the *new* server reaches the old one, when that differs from *source* (a private address).
    """

    source: Address
    target: Address
    databases: list[str]
    schemas: dict[str, list[str]] = field(default_factory=dict)
    rename: dict[str, str] = field(default_factory=dict)
    reach: Address | None = None

    def target_name(self, database: str) -> str:
        return self.rename.get(database, database)

    def name(self, database: str) -> str:
        """The publication, subscription and slot of one database's move."""
        return slot_for(self.target_name(database))


# ── checks before anything is touched ────────────────────────────────────


async def preflight(move: Move) -> dict[str, Any]:
    """What the two servers are, and every reason the move can't start (empty when it can)."""
    old, new = await facts(move.source), await facts(move.target)
    problems: list[str] = []
    if not old["superuser"]:
        problems.append(
            f"{move.source.shown()} is not a superuser on the old server (publishing and replicating need one)"
        )
    if not new["superuser"]:
        problems.append(
            f"{move.target.shown()} is not a superuser on the new server (subscribing needs one)"
        )
    if old["wal_level"] != "logical":
        problems.append(
            "the old server's wal_level is "
            f"{old['wal_level']!r}; replication needs 'logical'. Run `ALTER SYSTEM SET wal_level = logical` on it and restart "
            "Postgres once (a few seconds without the database), or add `-c wal_level=logical` to the data plane's Postgres command."
        )
    if new["version"] < old["version"]:
        problems.append(
            f"the new server runs Postgres {new['version']}, older than the old one's {old['version']}"
        )
    free = old["max_replication_slots"] - old["slots_used"]
    if free < len(move.databases):
        problems.append(
            f"the old server has {free} free replication slots and this move needs {len(move.databases)} (max_replication_slots)"
        )
    missing = [d for d in move.databases if d not in old["databases"]]
    if missing:
        problems.append(f"no database {', '.join(missing)} on the old server")
    if old["vector"] and not new["vector"]:
        problems.append(
            "the old server has pgvector and the new one doesn't (use the pgvector/pgvector image)"
        )
    for database in move.databases:
        target = move.target_name(database)
        if (
            target in new["databases"]
            and not await _is_moving(move, database)
            and await _has_tables(move.target.at(target))
        ):
            problems.append(
                f"{target} already exists on the new server and has tables; a move only fills new or empty databases"
            )
    dump = await tool_version("pg_dump")
    if dump < old["version"]:
        problems.append(
            f"pg_dump here is version {dump}, older than the old server ({old['version']})"
        )
    return {"old": old, "new": new, "problems": problems}


async def _has_tables(address: Address) -> bool:
    connection = await connect(address)
    try:
        return bool(
            await connection.fetchval(
                "SELECT 1 FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema') LIMIT 1"
            )
        )
    finally:
        await connection.close()


async def _is_moving(move: Move, database: str) -> bool:
    try:
        connection = await connect(move.target.at(move.target_name(database)))
    except MoveError:
        return False
    try:
        return bool(
            await connection.fetchval(
                "SELECT 1 FROM pg_subscription WHERE subname = $1", move.name(database)
            )
        )
    finally:
        await connection.close()


# ── start ────────────────────────────────────────────────────────────────


async def copy_roles(move: Move, log: Log) -> list[str]:
    """Every role of the old server that the new one doesn't have, with its password hash, settings and memberships. Roles the new
    server already has (its own superuser) are left exactly as they are."""
    out = (await run(tool("pg_dumpall"), "--roles-only", "--dbname", move.source.libpq())).decode()
    connection = await connect(move.target)
    try:
        existing = {
            row["rolname"] for row in await connection.fetch("SELECT rolname FROM pg_roles")
        }
        made: list[str] = []
        for statement in _statements(out):
            match = re.match(r'(?:CREATE|ALTER) ROLE ("(?:[^"]|"")+"|\S+?)[\s;]', statement)
            role = match.group(1).strip('"').replace('""', '"') if match else None
            if role is not None and (role in existing and role not in made):
                continue
            if role is not None and statement.startswith("CREATE ROLE"):
                made.append(role)
            try:
                await connection.execute(statement)
            except asyncpg.PostgresError as exc:
                if statement.startswith("GRANT"):
                    continue  # a membership naming a role that stays behind
                raise MoveError(f"could not copy a role to the new server: {exc}") from exc
        if made:
            log(f"roles: copied {', '.join(made)}")
        return made
    finally:
        await connection.close()


def _statements(sql: str) -> list[str]:
    lines = [
        line for line in sql.splitlines() if line and not line.startswith(("--", "SET ", "\\"))
    ]
    parts = (s.strip().rstrip(";").strip() for s in "\n".join(lines).split(";\n"))
    return [p + ";" for p in parts if p]


async def _owner(address: Address, database: str) -> str:
    connection = await connect(address)
    try:
        return await connection.fetchval(
            "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = $1", database
        )
    finally:
        await connection.close()


async def copy_shape(move: Move, database: str, log: Log) -> None:
    """Make *database* on the new server with exactly the old one's tables, indexes, functions, triggers and extensions, and no rows."""
    target = move.target_name(database)
    schemas = move.schemas.get(database)
    with tempfile.TemporaryDirectory() as folder:
        dump = os.path.join(folder, "shape.dump")
        create = not schemas and target == database
        args = [tool("pg_dump"), "--schema-only", "--format=custom", "--file", dump]
        for schema in schemas or []:
            args += ["--schema", schema]
        if create:
            args.append(
                "--create"
            )  # the database itself too: its owner, settings and who may connect
        await run(*args, "--dbname", move.source.at(database).libpq())
        existing = await _exists(move.target, target)
        if create and not existing:
            await run(
                tool("pg_restore"),
                "--create",
                "--exit-on-error",
                "--dbname",
                move.target.libpq(),
                dump,
            )
        else:
            if not existing:
                owner = await _owner(move.source, database)
                connection = await connect(move.target)
                try:
                    await connection.execute(
                        f"CREATE DATABASE {ident(target)} OWNER {ident(owner)}"
                    )
                    await connection.execute(f"REVOKE ALL ON DATABASE {ident(target)} FROM PUBLIC")
                finally:
                    await connection.close()
            if schemas:
                await _extensions(move, database)
            await run(
                tool("pg_restore"),
                "--exit-on-error",
                "--dbname",
                move.target.at(target).libpq(),
                dump,
            )
    log(
        f"{database}: shape copied to {move.target.at(target).shown()}"
        + (f" (schemas {', '.join(schemas)})" if schemas else "")
    )


async def _exists(server: Address, database: str) -> bool:
    connection = await connect(server)
    try:
        return bool(
            await connection.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", database)
        )
    finally:
        await connection.close()


async def _extensions(move: Move, database: str) -> None:
    """A part-moved database's extensions (a schema-only dump of some schemas leaves them out)."""
    source = await connect(move.source.at(database))
    try:
        rows = await source.fetch(
            "SELECT e.extname, n.nspname FROM pg_extension e JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname <> 'plpgsql'"
        )
    finally:
        await source.close()
    target = await connect(move.target.at(move.target_name(database)))
    try:
        for row in rows:
            await target.execute(f"CREATE SCHEMA IF NOT EXISTS {ident(row['nspname'])}")
            await target.execute(
                f"CREATE EXTENSION IF NOT EXISTS {ident(row['extname'])} WITH SCHEMA {ident(row['nspname'])}"
            )
    finally:
        await target.close()


def _published(schemas: list[str] | None) -> str:
    """The tables a move covers, as a WHERE clause on pg_tables (for the checks that list them)."""
    if schemas:
        return "schemaname IN (" + ", ".join(literal(s) for s in schemas) + ")"
    return (
        "schemaname NOT IN ('pg_catalog', 'information_schema') AND schemaname NOT LIKE 'pg_temp%'"
    )


async def publish(move: Move, database: str, log: Log) -> None:
    """Publish the database's tables on the old server, after giving every table without a primary key a full replica identity."""
    schemas = move.schemas.get(database)
    connection = await connect(move.source.at(database))
    try:
        keyless = await connection.fetch(
            f"""SELECT t.schemaname, t.tablename FROM pg_tables t
                JOIN pg_class c ON c.relname = t.tablename
                JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = t.schemaname
                WHERE {_published(schemas).replace("schemaname", "t.schemaname")}
                  AND c.relreplident = 'd'
                  AND NOT EXISTS (SELECT 1 FROM pg_index i WHERE i.indrelid = c.oid AND i.indisprimary)"""
        )
        for row in keyless:
            await connection.execute(
                f"ALTER TABLE {ident(row['schemaname'])}.{ident(row['tablename'])} REPLICA IDENTITY FULL"
            )
        if keyless:
            log(
                f"{database}: {len(keyless)} table(s) without a primary key now replicate by full row"
            )
        name = move.name(database)
        if not await connection.fetchval("SELECT 1 FROM pg_publication WHERE pubname = $1", name):
            scope = (
                "FOR TABLES IN SCHEMA " + ", ".join(ident(s) for s in schemas)
                if schemas
                else "FOR ALL TABLES"
            )
            await connection.execute(f"CREATE PUBLICATION {ident(name)} {scope}")
    finally:
        await connection.close()


async def subscribe(move: Move, database: str, log: Log) -> None:
    """Subscribe on the new server: it copies every row, then follows each change."""
    name = move.name(database)
    reach = (move.reach or move.source).at(database)
    connection = await connect(move.target.at(move.target_name(database)))
    try:
        if await connection.fetchval("SELECT 1 FROM pg_subscription WHERE subname = $1", name):
            log(f"{database}: already subscribed")
            return
        try:
            await connection.execute(
                f"CREATE SUBSCRIPTION {ident(name)} CONNECTION {literal(reach.conninfo())} PUBLICATION {ident(name)} "
                f"WITH (copy_data = true, slot_name = {literal(name)})"
            )
        except asyncpg.PostgresError as exc:
            raise MoveError(
                f"the new server could not subscribe to {reach.shown()}: {exc}. It must reach the old server's Postgres port "
                "directly (open the old data plane's firewall to the new server's address, or give how it reaches it with --reach)."
            ) from exc
    finally:
        await connection.close()
    log(f"{database}: replicating to the new server")


async def start(move: Move, log: Log) -> dict[str, Any]:
    """Begin the move. Nothing changes for the running plane except that its databases are now also published."""
    checked = await preflight(move)
    if checked["problems"]:
        raise MoveError("can't start the move:\n  - " + "\n  - ".join(checked["problems"]))
    await copy_roles(move, log)
    for database in move.databases:
        if not await _is_moving(move, database):
            await copy_shape(move, database, log)
        await publish(move, database, log)
        await subscribe(move, database, log)
    return checked


# ── following it ─────────────────────────────────────────────────────────


async def status(move: Move) -> list[dict[str, Any]]:
    """Per database: tables copied and following, bytes the new server is behind, and tables or columns it is missing."""
    out = []
    for database in move.databases:
        name = move.name(database)
        row: dict[str, Any] = {
            "database": database,
            "target": move.target_name(database),
            "subscription": name,
        }
        try:
            target = await connect(move.target.at(move.target_name(database)))
        except MoveError:
            out.append({**row, "state": "not started"})
            continue
        try:
            states = {
                r["srsubstate"]: r["n"]
                for r in await target.fetch(
                    """SELECT srsubstate::text AS srsubstate, count(*) AS n FROM pg_subscription_rel r
                       JOIN pg_subscription s ON s.oid = r.srsubid WHERE s.subname = $1 GROUP BY 1""",
                    name,
                )
            }
            subscribed = bool(
                await target.fetchval("SELECT 1 FROM pg_subscription WHERE subname = $1", name)
            )
        finally:
            await target.close()
        source = await connect(move.source.at(database))
        try:
            slot = await source.fetchrow(
                """SELECT active, pg_wal_lsn_diff(pg_current_wal_lsn(), confirmed_flush_lsn)::bigint AS behind
                   FROM pg_replication_slots WHERE slot_name = $1""",
                name,
            )
        finally:
            await source.close()
        total = sum(states.values())
        ready = states.get("r", 0)
        drift = await _drift(move, database)
        row.update(
            state="not started"
            if not subscribed
            else ("following" if total and ready == total else "copying"),
            tables=total,
            ready=ready,
            behind_bytes=int(slot["behind"]) if slot and slot["behind"] is not None else None,
            connected=bool(slot and slot["active"]),
            new_tables=drift["tables"],
            new_columns=drift["columns"],
        )
        out.append(row)
    return out


async def _columns(address: Address, schemas: list[str] | None) -> dict[str, list[str]]:
    connection = await connect(address)
    try:
        rows = await connection.fetch(
            f"""SELECT table_schema AS schemaname, table_name, column_name FROM information_schema.columns
                WHERE table_name IN (SELECT tablename FROM pg_tables WHERE {_published(schemas)})
                ORDER BY ordinal_position"""
        )
    finally:
        await connection.close()
    tables: dict[str, list[str]] = {}
    for r in rows:
        if schemas and r["schemaname"] not in schemas:
            continue
        if r["schemaname"] in ("pg_catalog", "information_schema"):
            continue
        tables.setdefault(f"{r['schemaname']}.{r['table_name']}", []).append(r["column_name"])
    return tables


async def _drift(move: Move, database: str) -> dict[str, list[str]]:
    schemas = move.schemas.get(database)
    old = await _columns(move.source.at(database), schemas)
    new = await _columns(move.target.at(move.target_name(database)), schemas)
    tables = sorted(set(old) - set(new))
    columns = sorted(f"{t}.{c}" for t in set(old) & set(new) for c in old[t] if c not in new[t])
    return {"tables": tables, "columns": columns}


async def refresh(move: Move, log: Log) -> None:
    """Bring over tables and columns made on the old server since the move started, then have the subscription pick them up."""
    for database in move.databases:
        drift = await _drift(move, database)
        if not drift["tables"] and not drift["columns"]:
            continue
        target_address = move.target.at(move.target_name(database))
        if drift["tables"]:
            with tempfile.TemporaryDirectory() as folder:
                dump = os.path.join(folder, "tables.dump")
                args = [tool("pg_dump"), "--schema-only", "--format=custom", "--file", dump]
                for table in drift["tables"]:
                    schema, name = table.split(".", 1)
                    args += ["--table", f"{ident(schema)}.{ident(name)}"]
                await run(*args, "--dbname", move.source.at(database).libpq())
                await run(
                    tool("pg_restore"), "--exit-on-error", "--dbname", target_address.libpq(), dump
                )
        if drift["columns"]:
            source = await connect(move.source.at(database))
            target = await connect(target_address)
            try:
                for item in drift["columns"]:
                    schema, table, column = item.split(".", 2)
                    kind = await source.fetchval(
                        """SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a
                           JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
                           WHERE n.nspname = $1 AND c.relname = $2 AND a.attname = $3""",
                        schema,
                        table,
                        column,
                    )
                    await target.execute(
                        f"ALTER TABLE {ident(schema)}.{ident(table)} ADD COLUMN IF NOT EXISTS {ident(column)} {kind}"
                    )
            finally:
                await source.close()
                await target.close()
        connection = await connect(target_address)
        try:
            await connection.execute(
                f"ALTER SUBSCRIPTION {ident(move.name(database))} REFRESH PUBLICATION WITH (copy_data = true)"
            )
        finally:
            await connection.close()
        log(
            f"{database}: added {len(drift['tables'])} table(s) and {len(drift['columns'])} column(s) to the move"
        )


async def verify(move: Move) -> list[dict[str, Any]]:
    """Exact row counts on both servers, per table. Meaningful once the move is following and writes are quiet."""
    out = []
    for database in move.databases:
        schemas = move.schemas.get(database)
        counts = []
        for address in (move.source.at(database), move.target.at(move.target_name(database))):
            connection = await connect(address)
            try:
                tables = await connection.fetch(
                    f"SELECT schemaname, tablename FROM pg_tables WHERE {_published(schemas)} ORDER BY 1, 2"
                )
                counts.append({
                    f"{t['schemaname']}.{t['tablename']}": await connection.fetchval(
                        f"SELECT count(*) FROM {ident(t['schemaname'])}.{ident(t['tablename'])}"
                    )
                    for t in tables
                })  # fmt: skip
            finally:
                await connection.close()
        old, new = counts
        differ = {
            t: (old.get(t), new.get(t))
            for t in sorted(set(old) | set(new))
            if old.get(t) != new.get(t)
        }
        out.append(
            {"database": database, "tables": len(old), "rows": sum(old.values()), "differ": differ}
        )
    return out


async def sync_sequences(move: Move, log: Log, *, margin: int = SEQUENCE_MARGIN) -> int:
    """Set every sequence on the new server past the old one's value (logical replication doesn't carry sequences). Only ever moves a
    sequence forward, so running it again is safe."""
    moved = 0
    for database in move.databases:
        schemas = move.schemas.get(database)
        source = await connect(move.source.at(database))
        try:
            rows = await source.fetch(
                f"SELECT schemaname, sequencename, last_value FROM pg_sequences WHERE {_published(schemas)} AND last_value IS NOT NULL"
            )
        finally:
            await source.close()
        if not rows:
            continue
        target = await connect(move.target.at(move.target_name(database)))
        try:
            for r in rows:
                name = f"{ident(r['schemaname'])}.{ident(r['sequencename'])}"
                current = await target.fetchval(
                    "SELECT last_value FROM pg_sequences WHERE schemaname = $1 AND sequencename = $2",
                    r["schemaname"],
                    r["sequencename"],
                )
                wanted = int(r["last_value"]) + margin
                if current is None or int(current) < wanted:
                    await target.execute(f"SELECT setval({literal(name)}, {wanted}, true)")
                    moved += 1
        finally:
            await target.close()
    if moved:
        log(f"sequences: {moved} set past the old server's values (+{margin})")
    return moved


async def wait_quiet(move: Move, log: Log, *, quiet: float = 10.0, timeout: float = 600.0) -> None:
    """Wait until every database is following, fully caught up, and nothing new has arrived for *quiet* seconds."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    calm_since: float | None = None
    while True:
        rows = await status(move)
        caught_up = all(
            r.get("state") == "following" and (r.get("behind_bytes") or 0) == 0 for r in rows
        )
        now = loop.time()
        if caught_up:
            calm_since = calm_since or now
            if now - calm_since >= quiet:
                return
        else:
            calm_since = None
        if now > deadline:
            behind = ", ".join(
                f"{r['database']}: {r.get('state')} {r.get('behind_bytes')} bytes behind"
                for r in rows
            )
            raise MoveError(f"the new server did not catch up within {int(timeout)}s ({behind})")
        await asyncio.sleep(1.0)


async def finish(move: Move, log: Log, *, quiet: float = 10.0, timeout: float = 600.0) -> None:
    """End the move once the plane uses the new server: wait for the last changes, set sequences, then remove the subscriptions and
    publications. The old databases stay as they were."""
    await wait_quiet(move, log, quiet=quiet, timeout=timeout)
    await sync_sequences(move, log)
    await stop(move, log)


async def stop(move: Move, log: Log, *, drop_target: bool = False) -> None:
    """Remove the move's subscriptions (and their slots on the old server) and publications. With *drop_target*, also the databases it
    made on the new server: abandoning a move before the switch."""
    for database in move.databases:
        name = move.name(database)
        try:
            target = await connect(move.target.at(move.target_name(database)))
        except MoveError:
            target = None
        if target is not None:
            try:
                if await target.fetchval("SELECT 1 FROM pg_subscription WHERE subname = $1", name):
                    await target.execute(f"DROP SUBSCRIPTION {ident(name)}")
            finally:
                await target.close()
        source = await connect(move.source.at(database))
        try:
            await source.execute(f"DROP PUBLICATION IF EXISTS {ident(name)}")
            if await source.fetchval(
                "SELECT 1 FROM pg_replication_slots WHERE slot_name = $1 AND NOT active", name
            ):
                await source.execute("SELECT pg_drop_replication_slot($1)", name)
        finally:
            await source.close()
        if drop_target:
            server = await connect(move.target)
            try:
                await server.execute(
                    f"DROP DATABASE IF EXISTS {ident(move.target_name(database))} WITH (FORCE)"
                )
            finally:
                await server.close()
        log(
            f"{database}: replication removed"
            + (" and its copy dropped from the new server" if drop_target else "")
        )
