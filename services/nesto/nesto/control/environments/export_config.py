"""``python -m nesto.control.environments.export_config``: print an old server's stored infrastructure settings as environment variables.

Older installs kept database, storage and mail settings on each environment (``infra``). They
now come from environment variables, so moving over is a matter of copying lines. This reads
what is stored and prints the equivalent ``<ENV>_*`` variables::

    python -m nesto.control.environments.export_config --database-url postgres://…   # the old server's platform database
    python -m nesto.control.environments.export_config --database-url postgres://… --env production

The output contains credentials: treat it like the ``.env`` it is meant to become. A password
stored as ``secret://NAME`` is printed as that reference, which is valid in a variable too.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Iterable, Mapping
from typing import Any

import asyncpg

from nesto.control.environments import envvars

#: The variables an environment's storage reads, and the ``infra.storage`` field each one replaces.
ENVIRONMENT_STORAGE = {
    "STORAGE_DRIVER": "driver",
    "STORAGE_ROOT": "root",
    "STORAGE_ENDPOINT": "endpoint",
    "STORAGE_PUBLIC_ENDPOINT": "public_endpoint",
    "STORAGE_BUCKET": "bucket",
    "STORAGE_REGION": "region",
    "STORAGE_ACCESS_KEY": "access_key",
    "STORAGE_SECRET_KEY": "secret_key",
    "STORAGE_PREFIX": "prefix",
    "STORAGE_PATH_STYLE": "path_style",
}

#: ``infra.mail`` field -> the variable key that replaces it.
MAIL_FIELDS = {
    "host": "MAIL_HOST",
    "port": "MAIL_PORT",
    "username": "MAIL_USERNAME",
    "password": "MAIL_PASSWORD",
    "use_ssl": "MAIL_USE_SSL",
    "use_tls": "MAIL_USE_TLS",
    "from": "MAIL_FROM",
    "reply_to": "MAIL_REPLY_TO",
    "suppress": "MAIL_SUPPRESS",
}
#: ``infra.storage`` field -> the variable key that replaces it.
STORAGE_FIELDS = {field: variable for variable, field in ENVIRONMENT_STORAGE.items()}


def _value(value: Any) -> str:
    text = str(value).lower() if isinstance(value, bool) else str(value)
    if text == "" or any(char in text for char in " #\"'$`\\"):
        return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$") + '"'
    return text


def render(environments: Iterable[tuple[str, Mapping[str, Any]]]) -> list[str]:
    """The ``.env`` lines for each ``(environment name, infra)`` pair that has anything stored."""
    lines: list[str] = []
    for name, infra in environments:
        prefix = envvars.prefix_for(name)
        block: list[str] = []
        if infra.get("database_url"):
            block.append(f"{prefix}_DATA_URL={_value(infra['database_url'])}")
        for field, value in (infra.get("storage") or {}).items():
            if field in STORAGE_FIELDS and value not in (None, ""):
                block.append(f"{prefix}_{STORAGE_FIELDS[field]}={_value(value)}")
        for field, value in (infra.get("mail") or {}).items():
            if field in MAIL_FIELDS and value not in (None, ""):
                block.append(f"{prefix}_{MAIL_FIELDS[field]}={_value(value)}")
        if block:
            lines += [f"# environment: {name}", *block, ""]
    return lines


async def stored_infra(database_url: str, only: str | None = None) -> list[tuple[str, Mapping[str, Any]]]:
    connection = await asyncpg.connect(database_url)
    try:
        rows = await connection.fetch("SELECT name, infra FROM pb_environments WHERE $1::text IS NULL OR name = $1 ORDER BY name", only)
    finally:
        await connection.close()
    return [(row["name"], json.loads(row["infra"] or "{}")) for row in rows]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m nesto.control.environments.export_config", description=__doc__
    )
    parser.add_argument("--env", help="print one environment only")
    parser.add_argument("--database-url", default=os.environ.get("PAWABASE_DATABASE_URL"), help="the old server's platform database")
    arguments = parser.parse_args(argv)
    if not arguments.database_url:
        parser.error("give --database-url")
    lines = render(asyncio.run(stored_infra(arguments.database_url, arguments.env)))
    if not lines:
        print("# nothing stored on the environments: nothing to move", file=sys.stderr)
        return 0
    print("\n".join(lines).rstrip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
