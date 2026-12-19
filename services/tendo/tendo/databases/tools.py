"""The Postgres client tools (``pg_dump``, ``pg_restore``) and the small questions asked of a server directly."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import os
import re
import ssl
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit, urlunsplit

import asyncpg

CHUNK = 1024 * 1024
DUMP_TIMEOUT = RESTORE_TIMEOUT = 45 * 60
LIST_TIMEOUT = 120
#: What the tools are given so a database that stops answering fails the backup instead of hanging it.
TOOL_ENV = {
    "PGCONNECT_TIMEOUT": "20",
    "PGOPTIONS": "-c lock_timeout=30000 -c statement_timeout=0 -c idle_in_transaction_session_timeout=0",
}
KEEPALIVES = {"keepalives": "1", "keepalives_idle": "30", "keepalives_interval": "10", "keepalives_count": "3"}


class BackupError(RuntimeError):
    """A backup that can't be made, found, read or restored, and why."""


# ── addresses ───────────────────────────────────────────────────────────


def on_database(url: str, name: str) -> str:
    """*url* with another database of the same server."""
    return urlunsplit(urlsplit(url)._replace(path=f"/{quote(name, safe='')}"))


def tool_url(url: str, workdir: str) -> str:
    """The address as the tools take it: ``sslmode`` instead of ``ssl``, a pinned certificate (``ssl_ca``) written to a file they can
    read, and the system's authorities for ``verify-full``."""
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query.pop("schema", None)
    mode = query.pop("sslmode", None) or {"true": "require", "1": "require", "false": "disable", "0": "disable"}.get(query.get("ssl", ""), query.get("ssl", ""))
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
    for key, value in KEEPALIVES.items():
        query.setdefault(key, value)
    return urlunsplit(("postgresql", parts.netloc, parts.path, urlencode(query), ""))


def libpq(url: str, workdir: str) -> tuple[str, dict[str, str]]:
    """The address for the tools with the password moved out of it into the environment (a command line is public)."""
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


def ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


# ── running them ────────────────────────────────────────────────────────


async def run(args: list[str], env: dict[str, str], timeout: float) -> tuple[int, str, str]:
    try:
        process = await asyncio.create_subprocess_exec(
            *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env={**os.environ, **TOOL_ENV, **env}
        )
    except FileNotFoundError as error:
        raise BackupError(f"{args[0]} is not installed here") from error
    try:
        out, err = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except BaseException as error:  # also when the app is stopping: never leave the tool running on its own
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        if isinstance(error, TimeoutError):
            raise BackupError(f"{args[0]} took longer than {int(timeout // 60)} minutes and was stopped") from error
        raise
    return process.returncode or 0, out.decode(errors="replace"), err.decode(errors="replace")


async def dump(url: str, target: Path, workdir: str) -> None:
    address, env = libpq(url, workdir)
    code, _, err = await run(["pg_dump", "--format=custom", "--no-owner", "--no-privileges", f"--file={target}", f"--dbname={address}"], env, DUMP_TIMEOUT)
    if code != 0:
        raise BackupError(f"pg_dump failed: {err.strip()[-400:]}")


async def contents(path: Path) -> str:
    """``pg_restore --list`` of a dump file."""
    code, listing, err = await run(["pg_restore", "--list", str(path)], {}, LIST_TIMEOUT)
    if code != 0:
        raise BackupError(f"the dump can't be read back: {err.strip()[-300:]}")
    return listing


_TABLE_ENTRY = re.compile(r"^\d+; \d+ \d+ TABLE (?!DATA |ATTACH )(\S+) (\S+) ", re.M)
_EXTENSION = re.compile(r"^\d+; \d+ \d+ EXTENSION - (\S+)", re.M)
_SKIPPED = re.compile(r"^\d+; \d+ \d+ (SCHEMA|EXTENSION|(COMMENT|ACL|SEC LABEL) - (SCHEMA|EXTENSION)) ")


def toc(listing: str) -> tuple[list[str], str]:
    """The schemas that hold something, and the server version. ``pg_dump`` does not list the default ``public`` schema as one it
    creates, so the schemas are read from the tables too."""
    found = set(re.findall(r"^\d+; \d+ \d+ SCHEMA - (\S+)", listing, re.M))
    found |= set(re.findall(r"^\d+; \d+ \d+ TABLE DATA (\S+) ", listing, re.M))
    found |= {schema for schema, _ in _TABLE_ENTRY.findall(listing)}
    version = re.search(r"Dumped from database version:? (\S+)", listing)
    return sorted(found - {"-"}), version.group(1) if version else ""


def tables_in(listing: str) -> set[tuple[str, str]]:
    return set(_TABLE_ENTRY.findall(listing))


def extensions_in(listing: str) -> list[str]:
    return sorted(set(_EXTENSION.findall(listing)))


def restore_list(listing: str, keep: set[str]) -> tuple[str, int]:
    """A contents listing with everything that must stay as it is taken out: schemas and extensions (they exist already, and dropping an
    extension drops its columns) and every object of a history table. Answers the list and how many entries went."""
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


# ── asking a server ─────────────────────────────────────────────────────


@contextlib.asynccontextmanager
async def connection(url: str) -> AsyncIterator[Any]:
    parts = urlsplit(url)
    try:
        opened = await asyncpg.connect(urlunsplit(parts._replace(scheme="postgresql")), timeout=15, command_timeout=60)
    except (OSError, asyncpg.PostgresError, TimeoutError) as error:
        raise BackupError(f"the database {unquote(parts.path.lstrip('/'))!r} can't be reached: {type(error).__name__}") from error
    try:
        yield opened
    finally:
        await opened.close()


async def estimates(url: str) -> dict[str, int]:
    """Rows per ``schema.table`` as Postgres estimates them (cheap, and only a guide)."""
    async with connection(url) as db:
        rows = await db.fetch("SELECT schemaname AS s, relname AS t, n_live_tup AS n FROM pg_stat_user_tables")
        return {f"{row['s']}.{row['t']}": int(row["n"]) for row in rows}


async def counts(url: str) -> dict[str, int]:
    """Every user table's real row count, by ``schema.table``."""
    async with connection(url) as db:
        tables = await db.fetch(
            "SELECT table_schema AS s, table_name AS t FROM information_schema.tables WHERE table_type = 'BASE TABLE' "
            "AND table_schema <> 'information_schema' AND table_schema NOT LIKE 'pg\\_%'"
        )
        return {f"{r['s']}.{r['t']}": int(await db.fetchval(f"SELECT count(*) FROM {ident(r['s'])}.{ident(r['t'])}")) for r in tables}


async def owner(db: Any) -> str:
    """The role that owns the connected database: what its service signs in as, so what it restores must belong to."""
    return await db.fetchval("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = current_database()")


# ── files ───────────────────────────────────────────────────────────────


async def file_chunks(path: Path) -> AsyncIterator[bytes]:
    with path.open("rb") as handle:
        while data := await asyncio.to_thread(handle.read, CHUNK):
            yield data


async def one_chunk(data: bytes) -> AsyncIterator[bytes]:
    yield data


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while data := handle.read(CHUNK):
            digest.update(data)
    return digest.hexdigest()
