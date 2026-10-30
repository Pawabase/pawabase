"""``pawabase-server agent serve | key | credentials | check``: running the agent service and making what it needs.

    agent serve                              run the service (PAWABASE_AGENT_SERVICE_HOST / _PORT)
    agent key create NAME [--role admin|read]   make an API key (printed once); list; revoke REF
    agent credentials [--admin-role NAME]    generate the secret seed, a password for the Postgres administrator role and the SQL that makes it
    agent check                              can this machine reach the data plane's Postgres and S3?

Reaching this command line means having the installation's configuration and database, the same authority as running the server, so there is
no sign-in here; keys are how everything else gets in.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import secrets
import sys

from pawabase_server.agent.service import keys
from pawabase_server.agent.service.dataplane import DataPlane
from pawabase_server.db.database import database
from pawabase_server.settings import Settings

COMMANDS = ("serve", "key", "credentials", "check")


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(prog="pawabase-server agent", add_help=True)
    root.add_argument("--json", action="store_true", help="print JSON")
    sub = root.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve")
    sub.add_parser("check")
    cred = sub.add_parser("credentials")
    cred.add_argument("--admin-role", default="pawabase_admin")
    key = sub.add_parser("key").add_subparsers(dest="key_cmd", required=True)
    create = key.add_parser("create")
    create.add_argument("name")
    create.add_argument("--role", choices=keys.ROLES, default="admin")
    key.add_parser("list")
    key.add_parser("revoke").add_argument("ref")
    return root


def credentials(admin_role: str) -> dict[str, str]:
    """Fresh values for a new data plane. Nothing is stored: the operator puts them where they belong."""
    seed = secrets.token_hex(24)
    password = secrets.token_hex(20)
    return {
        "PAWABASE_AGENT_SECRET_SEED": seed,
        "admin_role": admin_role,
        "admin_password": password,
        "PAWABASE_AGENT_ADMIN_DATABASE_URL": f"postgres://{admin_role}:{password}@<postgres-host>:5432/postgres",
        "sql": (f"CREATE ROLE {admin_role} WITH LOGIN PASSWORD '{password}' CREATEROLE CREATEDB;"),
    }


async def run(argv: list[str], settings: Settings) -> int:
    args = parser().parse_args(argv)
    if args.cmd == "serve":
        from pawabase_server.agent.service.serve import serve

        logging.basicConfig(
            level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s"
        )
        await serve(settings)
        return 0
    if args.cmd == "credentials":
        made = credentials(args.admin_role)
        if args.json:
            print(json.dumps(made, indent=2))
        else:
            print(
                "# Put these in the agent service's environment (.env). Keep the seed: it derives every project's database password."
            )
            print(f"PAWABASE_AGENT_SECRET_SEED={made['PAWABASE_AGENT_SECRET_SEED']}")
            print(f"PAWABASE_AGENT_ADMIN_DATABASE_URL={made['PAWABASE_AGENT_ADMIN_DATABASE_URL']}")
            print("\n# Run once on the Postgres server that projects' databases live on:")
            print(made["sql"])
            print("\n# Then make a key for Pawabase Cloud:  pawabase-server agent key create cloud")
        return 0
    if args.cmd == "check":
        report = await DataPlane.from_settings(settings).check()
        print(json.dumps(report, indent=2))
        return 0 if report["ok"] else 1
    async with database(settings):
        if args.key_cmd == "create":
            try:
                full, key = await keys.create_key(args.name, args.role)
            except ValueError as error:
                print(f"error: {error}", file=sys.stderr)
                return 64
            if args.json:
                print(json.dumps({**keys.view(key), "key": full}))
            else:
                print(
                    f"key {key.id} ({key.name}, {key.role}) created. It is shown once:\n\n{full}\n"
                )
            return 0
        if args.key_cmd == "list":
            rows = [keys.view(k) for k in await keys.AgentKey.all().order_by("created_at")]
            if args.json:
                print(json.dumps(rows, indent=2))
            else:
                for row in rows:
                    state = "revoked" if row["revoked_at"] else "live"
                    print(
                        f"{row['id']}  {row['name']:<24} {row['role']:<6} {state}  last used {row['last_used_at'] or 'never'}"
                    )
            return 0
        revoked = await keys.revoke_key(args.ref)
        if revoked is None:
            print(f"error: no key {args.ref!r}", file=sys.stderr)
            return 1
        print(f"key {revoked.id} ({revoked.name}) revoked")
        return 0


def main(argv: list[str], settings: Settings) -> int:
    try:
        return asyncio.run(run(argv, settings))
    except KeyboardInterrupt:
        return 0
