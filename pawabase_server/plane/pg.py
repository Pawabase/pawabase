"""Talking to the Postgres servers a move reads from and writes to: addresses, connections, and the client tools (pg_dump, pg_restore,
pg_dumpall) that copy a database's shape exactly.

Every address here is an *admin* address: a superuser on that server, reached directly (not through PgBouncer, which pools in
transaction mode and so cannot hold the session a dump or a replication slot needs).
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

import asyncpg

#: Databases a move never copies: the server's own.
SYSTEM_DATABASES = {"postgres", "template0", "template1"}
#: Names a move gives what it creates, so they are easy to find and never collide with a user's.
PREFIX = "pb_move"
SAFE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$-]{0,62}$")


class MoveError(Exception):
    """A move that can't go on, with what to do about it."""


@dataclass(frozen=True)
class Address:
    """A Postgres address, split so its host or database can be changed and so it can be shown without its password."""

    url: str

    @property
    def parts(self) -> Any:
        return urlsplit(self.url)

    @property
    def host(self) -> str:
        return self.parts.hostname or ""

    @property
    def port(self) -> int:
        return self.parts.port or 5432

    @property
    def database(self) -> str:
        return unquote(self.parts.path.lstrip("/")) or "postgres"

    @property
    def user(self) -> str:
        return unquote(self.parts.username or "")

    @property
    def password(self) -> str:
        return unquote(self.parts.password or "")

    @property
    def query(self) -> dict[str, str]:
        return dict(parse_qsl(self.parts.query))

    def at(self, database: str) -> Address:
        """The same server, another database."""
        p = self.parts
        return Address(urlunsplit((p.scheme, p.netloc, "/" + quote(database), p.query, "")))

    def shown(self) -> str:
        """For logs: user@host:port/database, never the password."""
        return f"{self.user}@{self.host}:{self.port}/{self.database}"

    def libpq(self) -> str:
        """For the client tools and for a subscription's connection string: libpq reads ``sslmode``, not Pawabase's ``ssl``."""
        query = self.query
        if "ssl" in query and "sslmode" not in query:
            mode = query.pop("ssl")
            query["sslmode"] = {
                "true": "require",
                "false": "disable",
                "1": "require",
                "0": "disable",
            }.get(mode, mode)
        else:
            query.pop("ssl", None)
        p = self.parts
        return urlunsplit(("postgresql", p.netloc, p.path, urlencode(query), ""))

    def conninfo(self) -> str:
        """A ``key=value`` connection string, the form CREATE SUBSCRIPTION takes."""
        pairs = {
            "host": self.host,
            "port": str(self.port),
            "dbname": self.database,
            "user": self.user,
            "password": self.password,
        }
        query = self.query
        mode = query.get("sslmode") or {"true": "require", "false": "disable"}.get(
            query.get("ssl", ""), query.get("ssl", "")
        )
        if mode:
            pairs["sslmode"] = mode
        return " ".join(
            f"{k}='{v.replace(chr(92), chr(92) * 2).replace(chr(39), chr(92) + chr(39))}'"
            for k, v in pairs.items()
            if v
        )


def swap_host(url: str, old_host: str, new_host: str, ports: dict[int, int] | None = None) -> str:
    """*url* pointed at *new_host* when it points at *old_host* (ports mapped by *ports*); anything else is returned as it was."""
    parts = urlsplit(url)
    if not parts.hostname or parts.hostname != old_host:
        return url
    port = parts.port
    if port is not None and ports and port in ports:
        port = ports[port]
    userinfo = parts.netloc.rsplit("@", 1)[0] + "@" if "@" in parts.netloc else ""
    host = f"[{new_host}]" if ":" in new_host else new_host
    netloc = f"{userinfo}{host}{':' + str(port) if port else ''}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))


def ident(name: str) -> str:
    """A quoted identifier."""
    return '"' + name.replace('"', '""') + '"'


def literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def slot_for(database: str) -> str:
    """The replication slot and subscription a move makes for *database* (63 characters at most, letters, digits and _)."""
    clean = re.sub(r"[^a-z0-9_]", "_", database.lower())
    return f"{PREFIX}_{clean}"[:63]


async def connect(address: Address, *, timeout: float = 15) -> asyncpg.Connection:
    try:
        return await asyncpg.connect(address.url, timeout=timeout, command_timeout=600)
    except (OSError, asyncpg.PostgresError, TimeoutError) as exc:
        raise MoveError(f"cannot reach {address.shown()}: {type(exc).__name__}: {exc}") from exc


async def facts(address: Address) -> dict[str, Any]:
    """What a move needs to know about a server before it starts."""
    connection = await connect(address)
    try:
        return {
            "version": int(await connection.fetchval("SHOW server_version_num")) // 10000,
            "superuser": bool(
                await connection.fetchval(
                    "SELECT rolsuper FROM pg_roles WHERE rolname = current_user"
                )
            ),
            "wal_level": await connection.fetchval("SHOW wal_level"),
            "max_replication_slots": int(await connection.fetchval("SHOW max_replication_slots")),
            "slots_used": int(
                await connection.fetchval("SELECT count(*) FROM pg_replication_slots")
            ),
            "databases": [
                row["datname"]
                for row in await connection.fetch(
                    "SELECT datname FROM pg_database WHERE NOT datistemplate AND datallowconn ORDER BY datname"
                )
                if row["datname"] not in SYSTEM_DATABASES
            ],
            "vector": bool(
                await connection.fetchval(
                    "SELECT 1 FROM pg_available_extensions WHERE name = 'vector'"
                )
            ),
        }
    finally:
        await connection.close()


# ── the client tools ─────────────────────────────────────────────────────


def tool(name: str) -> str:
    """The path of a client tool (pg_dump, pg_restore, pg_dumpall), refusing one older than the servers need."""
    found = os.environ.get(f"PAWABASE_{name.upper()}") or shutil.which(name)
    if not found:
        raise MoveError(
            f"{name} is not installed here; the Pawabase image has it (run the move from the plane's tools container)"
        )
    return found


async def run(*args: str, stdin: bytes | None = None, env: dict[str, str] | None = None) -> bytes:
    """Run a client tool and return what it printed, or raise with what it said went wrong."""
    process = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**os.environ, **(env or {})},
    )
    out, err = await process.communicate(stdin)
    if process.returncode != 0:
        text = err.decode(errors="replace").strip().splitlines()
        raise MoveError(
            f"{os.path.basename(args[0])} failed: {' | '.join(text[-4:]) or f'exit {process.returncode}'}"
        )
    return out


async def tool_version(name: str) -> int:
    out = await run(tool(name), "--version")
    match = re.search(rb"(\d+)(?:\.\d+)?", out)
    return int(match.group(1)) if match else 0
