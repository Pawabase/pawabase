#!/usr/bin/env python3
"""Read, check and render the deployment topology (deploy/topology.yml).

    topology.py validate [--file F]
    topology.py registry [--file F]                                 the image repository named in the topology (may be empty)
    topology.py matrix --tag TAG [--cells a,b|all] [--file F]       the workflow's job matrices, as JSON
    topology.py get CELL api.host [--file F]                        one value, for shell scripts
    topology.py render-env CELL [--tag T] [--file F]                an API server's .env: topology + secrets from the environment
    topology.py render-data-env CELL [--file F]                     a data server's .env
    topology.py allowed-sources CELL [--file F]                     the data server's firewall list
    topology.py secrets CELL --side api|data [--file F]             the secret names a side needs, and which are missing

Secrets are never written to the topology file: they are read from environment variables of the same names.
Only the standard library and PyYAML are used.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote

import yaml

DEFAULT_FILE = Path(__file__).resolve().parents[1] / "topology.yml"
CODE = re.compile(r"^[a-z][a-z0-9-]{1,62}$")
HOST = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.:-]*[A-Za-z0-9])?$")
TAG = re.compile(r"^v\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$")

API_DEFAULTS = {
    "user": "deploy",
    "port": 22,
    "dir": "/opt/pawabase",
    "workers": 2,
    "canary": False,
    "prerelease": False,
    "deploy": True,
    "gateway_port": 8080,
    "agent_port": 8090,
    "trusted_proxies": "private",
    "project": "pawabase",
    "env": {},
}
DATA_DEFAULTS = {
    "user": "deploy",
    "port": 22,
    "dir": "/opt/pawabase-data",
    "pgbouncer_port": 6432,
    "postgres_port": 5432,
    "s3_port": 9000,
    "redis_port": 6379,
    "allow_from": "auto",  # the API server's address as the data server sees it; "auto": up.sh finds it
    "ssh_key_on_api": "",  # with ssh_via: api, the private key ON THE API SERVER that logs in to the data server (for example ~/keypair.pem)
    "ssh_via": "",  # "api": the data server has no public address; GitHub's runner reaches it through the cell's API server (a jump host)
    "core_database": "pawabase_core",
    "core_role": "plane_core",
    "core_bucket": "pawabase-core",
    # sized for a 4 GB server shared with PgBouncer, MinIO and Redis; raise them on a bigger one (about a quarter of the RAM for the first)
    "pg_shared_buffers": "768MB",
    "pg_effective_cache_size": "2GB",
    "pg_memory_limit": "2560m",
    "redis_maxmemory": "512mb",
    "agent_role": "pawabase_agent",
    "s3_user": "pawabase",
    "sslmode": "verify-full",
    "bind": "",
}
API_REQUIRED = ("host", "url", "agent_url", "studio_origin")
DATA_REQUIRED = ("host",)

# Secret names. API side: what a tag deploy needs. Data side: only the bootstrap and data-plane workflows.
API_SECRETS = [
    "SSH_PASSWORD",
    "SSH_KNOWN_HOSTS",
    "PLANE_INTERNAL_SECRET",
    "PLANE_JWT_SECRET",
    "PLANE_MASTER_KEY",
    "STUDIO_SECRET",
    "AGENT_SEED",
    "AGENT_ADMIN_PASSWORD",
    "CORE_DB_PASSWORD",
    "DP_REDIS_PASSWORD",
    "DP_MINIO_ROOT_PASSWORD",
]
API_OPTIONAL = [
    "DP_CA_B64",
    "MAIL_HOST",
    "MAIL_PORT",
    "MAIL_USERNAME",
    "MAIL_PASSWORD",
    "MAIL_FROM",
    "SENDLY_KEY",
    "SENDLY_FROM",
    "SENDLY_WEBHOOK_SECRET",
    "REGISTRY_USER",
    "REGISTRY_TOKEN",
]
#: Needed on the data side only when the data server is reached through the API server (data.ssh_via: api): the API server's own login.
JUMP_SECRETS = ["JUMP_SSH_PASSWORD", "JUMP_SSH_KNOWN_HOSTS"]
DATA_SECRETS = [
    "DATA_SSH_PASSWORD",
    "DATA_SSH_KNOWN_HOSTS",
    "DP_PG_ADMIN_PASSWORD",
    "DP_PGBOUNCER_PASSWORD",
    "DP_MINIO_ROOT_PASSWORD",
    "DP_REDIS_PASSWORD",
    "CORE_DB_PASSWORD",
    "AGENT_ADMIN_PASSWORD",
]

#: The secrets the pipeline makes itself (deploy/bin/generate-secrets.sh): name -> random bytes (hex, so twice as many characters). Anything not here
#: is something only a person can know (the servers' SSH passwords and host keys, the mail credentials).
GENERATED = {
    "PLANE_INTERNAL_SECRET": 32,
    "PLANE_JWT_SECRET": 32,
    "PLANE_MASTER_KEY": 32,
    "STUDIO_SECRET": 32,
    "AGENT_SEED": 24,
    "AGENT_ADMIN_PASSWORD": 20,
    "CORE_DB_PASSWORD": 20,
    "DP_REDIS_PASSWORD": 32,
    "DP_MINIO_ROOT_PASSWORD": 32,
    "DP_PG_ADMIN_PASSWORD": 32,
    "DP_PGBOUNCER_PASSWORD": 32,
}


def generated(cell: str) -> list[dict]:
    """What to generate for a cell. All of a cell's secrets live in ONE GitHub environment (named like the cell); ``sides`` says which server uses each
    (``api``, ``data`` or both: the database, Redis and MinIO passwords must be the same on the two servers)."""
    found = []
    for name, size in GENERATED.items():
        sides = [
            side for side, names in (("api", API_SECRETS), ("data", DATA_SECRETS)) if name in names
        ]
        if sides:
            found.append({"name": name, "bytes": size, "environments": [cell], "sides": sides})
    return found


class TopologyError(Exception):
    pass


def load(path: str | Path | None = None) -> dict:
    file = Path(path) if path else DEFAULT_FILE
    try:
        raw = yaml.safe_load(file.read_text()) or {}
    except (OSError, yaml.YAMLError) as error:
        raise TopologyError(f"cannot read {file}: {error}") from error
    return normalise(raw)


def normalise(raw: dict) -> dict:
    cells = raw.get("cells")
    if not isinstance(cells, dict) or not cells:
        raise TopologyError("the topology needs a `cells:` map with at least one cell")
    out: dict = {"registry": str(raw.get("registry") or ""), "cells": {}}
    problems: list[str] = []
    for code, cell in cells.items():
        where = f"cells.{code}"
        if not CODE.match(str(code)):
            problems.append(
                f"{where}: the code must be lowercase letters, numbers and dashes, starting with a letter"
            )
        if (
            not isinstance(cell, dict)
            or not isinstance(cell.get("api"), dict)
            or not isinstance(cell.get("data"), dict)
        ):
            problems.append(f"{where}: needs both `api:` and `data:`")
            continue
        unknown = set(cell) - {"name", "api", "data"}
        if unknown:
            problems.append(f"{where}: unknown keys {sorted(unknown)}")
        api = {**API_DEFAULTS, **cell["api"]}
        data = {**DATA_DEFAULTS, **cell["data"]}
        data.setdefault("ssh_host", data.get("host"))
        data["ssh_host"] = cell["data"].get("ssh_host") or data.get("host")
        data["bind"] = cell["data"].get("bind") or data.get("host")
        for key in API_REQUIRED:
            if not api.get(key):
                problems.append(f"{where}.api.{key} is required")
        for key in DATA_REQUIRED:
            if not data.get(key):
                problems.append(f"{where}.data.{key} is required")
        for side, block, allowed in (
            ("api", api, set(API_DEFAULTS) | set(API_REQUIRED)),
            ("data", data, set(DATA_DEFAULTS) | set(DATA_REQUIRED) | {"ssh_host"}),
        ):
            extra = set(cell[side]) - allowed
            if extra:
                problems.append(f"{where}.{side}: unknown keys {sorted(extra)}")
            for hostkey in ("host", "ssh_host"):
                if block.get(hostkey) and not HOST.match(str(block[hostkey])):
                    problems.append(
                        f"{where}.{side}.{hostkey}: {block[hostkey]!r} is not a host name or address"
                    )
        if data.get("ssh_via") not in ("", "api", None):
            problems.append(
                f"{where}.data.ssh_via must be empty or `api` (reach the data server through the API server)"
            )
        for key in ("url", "agent_url", "studio_origin"):
            if api.get(key) and not str(api[key]).startswith(("https://", "http://")):
                problems.append(
                    f"{where}.api.{key} must start with https:// (or http:// for a local plane)"
                )
        allow = data.get("allow_from", "auto")
        if allow != "auto" and (
            not isinstance(allow, list) or not all(isinstance(x, str) and x for x in allow)
        ):
            problems.append(
                f"{where}.data.allow_from must be a list of addresses, or `auto` (up.sh finds the API server's address itself)"
            )
        if not isinstance(api.get("env"), dict):
            problems.append(f"{where}.api.env must be a map of extra environment variables")
        if int(api["workers"]) < 1:
            problems.append(f"{where}.api.workers must be at least 1")
        out["cells"][str(code)] = {"name": str(cell.get("name") or code), "api": api, "data": data}
    ports: dict[tuple[str, int], str] = {}
    for code, cell in out["cells"].items():
        for key in ("gateway_port", "agent_port"):
            slot = (str(cell["api"]["host"]), int(cell["api"][key]))
            if slot in ports:
                problems.append(
                    f"cells.{code}.api.{key}: port {slot[1]} on {slot[0]} is already used by {ports[slot]}"
                )
            ports[slot] = code
    if problems:
        raise TopologyError("\n".join(problems))
    return out


def pick(topology: dict, cell: str) -> dict:
    if cell not in topology["cells"]:
        raise TopologyError(f"no cell {cell!r}; the topology has: {', '.join(topology['cells'])}")
    return topology["cells"][cell]


def is_prerelease(tag: str) -> bool:
    return "-" in tag.lstrip("v")


def matrix(topology: dict, tag: str, wanted: str = "all") -> dict:
    """Which cells a tag goes to, and in what order: canary cells first, then the rest."""
    if not TAG.match(tag):
        raise TopologyError(
            f"{tag!r} is not a release tag (vMAJOR.MINOR.PATCH or vMAJOR.MINOR.PATCH-rc.1)"
        )
    chosen = (
        [c for c in topology["cells"]]
        if wanted in ("", "all")
        else [c.strip() for c in wanted.split(",") if c.strip()]
    )
    unknown = [c for c in chosen if c not in topology["cells"]]
    if unknown:
        raise TopologyError(f"unknown cell(s): {', '.join(unknown)}")
    targets = []
    for code in chosen:
        api = topology["cells"][code]["api"]
        if not api["deploy"]:
            continue
        if is_prerelease(tag) and not api["prerelease"] and wanted in ("", "all"):
            continue  # a release candidate only goes to staging cells unless someone names the cell
        targets.append(code)
    flagged = [c for c in targets if topology["cells"][c]["api"]["canary"]]
    canary = flagged[:1] or targets[:1]
    rest = [c for c in targets if c not in canary]
    entry = lambda code: {"cell": code, "name": topology["cells"][code]["name"]}  # noqa: E731
    return {
        "canary": {"include": [entry(c) for c in canary]},
        "rest": {"include": [entry(c) for c in rest]},
        "has_canary": bool(canary),
        "has_rest": bool(rest),
        "prerelease": is_prerelease(tag),
        "cells": targets,
    }


def lookup(topology: dict, cell: str, path: str):
    value = pick(topology, cell)
    for part in path.split("."):
        if not isinstance(value, dict) or part not in value:
            raise TopologyError(f"cells.{cell} has no {path}")
        value = value[part]
    return value


def secret(name: str, *, required: bool = True) -> str:
    value = os.environ.get(name, "")
    if required and not value:
        raise TopologyError(f"the secret {name} is not set")
    return value


def missing(names: list[str]) -> list[str]:
    return [n for n in names if not os.environ.get(n)]


def render_env(topology: dict, code: str) -> str:
    cell = pick(topology, code)
    api, data = cell["api"], cell["data"]
    q = lambda value: quote(value, safe="")  # noqa: E731
    host, ssl = data["host"], data["sslmode"]
    ca = secret("DP_CA_B64", required=False)
    if ssl in ("verify-full", "verify-ca") and not ca:
        raise TopologyError(
            "data.sslmode is verify-full but DP_CA_B64 (the data server's certificate, base64) is not set"
        )
    core = f"postgres://{data['core_role']}:{q(secret('CORE_DB_PASSWORD'))}@{host}:{data['pgbouncer_port']}/{data['core_database']}?ssl={ssl}"
    admin = f"postgres://{data['agent_role']}:{q(secret('AGENT_ADMIN_PASSWORD'))}@{host}:{data['postgres_port']}/postgres"
    projects = json.dumps(
        {
            "data": f"postgres://{{role}}:{{password}}@{host}:{data['pgbouncer_port']}/{{database}}?ssl={ssl}"
        },
        separators=(",", ":"),
    )
    lines = [
        "# Written by the deploy workflow from deploy/topology.yml and the cell's secrets. Do not edit by hand:",
        "# a hand edit is detected and the next deploy refuses to overwrite it.",
        f"PAWABASE_INTERNAL_SECRET={secret('PLANE_INTERNAL_SECRET')}",
        f"PAWABASE_JWT_MASTER_SECRET={secret('PLANE_JWT_SECRET')}",
        f"PAWABASE_MASTER_KEY={secret('PLANE_MASTER_KEY')}",
        "PAWABASE_PROJECT_NAME=Pawabase",
        f"PAWABASE_NAMESPACE={code}",
        f"PAWABASE_PUBLIC_URL={api['url']}",
        f"PAWABASE_PUBLIC_GATEWAY_URL={api['url']}",
        f"PAWABASE_TRUSTED_PROXIES={api['trusted_proxies']}",
        f"PAWABASE_GATEWAY_PORT={api['gateway_port']}",
        f"PAWABASE_AGENT_PORT={api['agent_port']}",
        f"PAWABASE_DATABASE_URL={core}",
        "PAWABASE_DB_POOL_MIN=0",
        "PAWABASE_DB_POOL_MAX=10",
        "PAWABASE_DB_STATEMENT_CACHE_SIZE=0",
        f"PAWABASE_REDIS_URL=redis://:{q(secret('DP_REDIS_PASSWORD'))}@{host}:{data['redis_port']}/0",
        f"PAWABASE_STORAGE_ENDPOINT=http://{host}:{data['s3_port']}",
        f"PAWABASE_STORAGE_BUCKET={data['core_bucket']}",
        f"PAWABASE_STORAGE_ACCESS_KEY={data['s3_user']}",
        f"PAWABASE_STORAGE_SECRET_KEY={secret('DP_MINIO_ROOT_PASSWORD')}",
        "PAWABASE_STORAGE_REGION=us-east-1",
        "PAWABASE_STORAGE_PATH_STYLE=true",
        f"PAWABASE_STUDIO_API_SECRET={secret('STUDIO_SECRET')}",
        f"PAWABASE_STUDIO_ORIGINS={api['studio_origin']}",
        "PAWABASE_SQL_ISOLATION=off",
        f"PAWABASE_AGENT_SECRET_SEED={secret('AGENT_SEED')}",
        f"PAWABASE_AGENT_ADMIN_DATABASE_URL={admin}",
        f"PAWABASE_AGENT_DATABASES={projects}",
        "PAWABASE_AGENT_DATABASE_HOST=data",
        f"PAWABASE_AGENT_S3_ENDPOINT=http://{host}:{data['s3_port']}",
        f"PAWABASE_AGENT_S3_ACCESS_KEY={data['s3_user']}",
        f"PAWABASE_AGENT_S3_SECRET_KEY={secret('DP_MINIO_ROOT_PASSWORD')}",
    ]
    if ca:
        lines.append(f"PAWABASE_EXTRA_CA_B64={ca}")
    for name, key in (
        ("MAIL_HOST", "PAWABASE_MAIL_HOST"),
        ("MAIL_PORT", "PAWABASE_MAIL_PORT"),
        ("MAIL_USERNAME", "PAWABASE_MAIL_USERNAME"),
        ("MAIL_PASSWORD", "PAWABASE_MAIL_PASSWORD"),
        ("MAIL_FROM", "PAWABASE_MAIL_FROM"),
        ("SENDLY_KEY", "PAWABASE_SENDLY_KEY"),
        ("SENDLY_FROM", "PAWABASE_SENDLY_FROM"),
        ("SENDLY_WEBHOOK_SECRET", "PAWABASE_SENDLY_WEBHOOK_SECRET"),
    ):
        if value := secret(name, required=False):
            lines.append(f"{key}={value}")
    for key, value in sorted(api["env"].items()):
        if not re.match(r"^[A-Z][A-Z0-9_]*$", str(key)) or "\n" in str(value):
            raise TopologyError(
                f"cells.{code}.api.env: {key!r} is not a valid variable name or its value has a line break"
            )
        lines.append(f"{key}={value}")
    return "\n".join(lines) + "\n"


def render_data_env(topology: dict, code: str) -> str:
    data = pick(topology, code)["data"]
    return (
        "\n".join(
            [
                "# Written by the data-plane workflow from deploy/topology.yml and the cell's secrets. Do not edit by hand.",
                f"DATA_PLANE_BIND={data['bind']}",
                f"DATA_PLANE_PGBOUNCER_PORT={data['pgbouncer_port']}",
                f"DATA_PLANE_POSTGRES_PORT={data['postgres_port']}",
                f"DATA_PLANE_S3_PORT={data['s3_port']}",
                f"DATA_PLANE_REDIS_PORT={data['redis_port']}",
                f"DATA_PLANE_PG_ADMIN_PASSWORD={secret('DP_PG_ADMIN_PASSWORD')}",
                f"DATA_PLANE_PGBOUNCER_PASSWORD={secret('DP_PGBOUNCER_PASSWORD')}",
                f"DATA_PLANE_MINIO_ROOT_USER={data['s3_user']}",
                f"DATA_PLANE_MINIO_ROOT_PASSWORD={secret('DP_MINIO_ROOT_PASSWORD')}",
                f"DATA_PLANE_REDIS_PASSWORD={secret('DP_REDIS_PASSWORD')}",
                f"DATA_PLANE_CORE_DATABASE={data['core_database']}",
                f"DATA_PLANE_CORE_ROLE={data['core_role']}",
                f"DATA_PLANE_CORE_PASSWORD={secret('CORE_DB_PASSWORD')}",
                f"DATA_PLANE_CORE_BUCKET={data['core_bucket']}",
                f"DATA_PLANE_AGENT_ROLE={data['agent_role']}",
                f"DATA_PLANE_AGENT_PASSWORD={secret('AGENT_ADMIN_PASSWORD')}",
                f"DATA_PLANE_CERT_NAME={data['host']}",
                f"DATA_PLANE_PG_SHARED_BUFFERS={data['pg_shared_buffers']}",
                f"DATA_PLANE_PG_EFFECTIVE_CACHE_SIZE={data['pg_effective_cache_size']}",
                f"DATA_PLANE_PG_MEMORY_LIMIT={data['pg_memory_limit']}",
                f"DATA_PLANE_REDIS_MAXMEMORY={data['redis_maxmemory']}",
            ]
        )
        + "\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="topology.py")
    parser.add_argument("--file", default=None)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    sub.add_parser("registry")
    m = sub.add_parser("matrix")
    m.add_argument("--tag", required=True)
    m.add_argument("--cells", default="all")
    g = sub.add_parser("get")
    g.add_argument("cell")
    g.add_argument("path")
    sub.add_parser("render-env").add_argument("cell")
    sub.add_parser("render-data-env").add_argument("cell")
    sub.add_parser("allowed-sources").add_argument("cell")
    sub.add_parser("generated").add_argument("cell")
    s = sub.add_parser("secrets")
    s.add_argument("cell")
    s.add_argument("--side", choices=["api", "data"], required=True)
    args = parser.parse_args(argv)
    try:
        topology = load(args.file)
        if args.cmd == "validate":
            print(f"ok: {len(topology['cells'])} cell(s): {', '.join(topology['cells'])}")
        elif args.cmd == "registry":
            print(topology["registry"])
        elif args.cmd == "matrix":
            print(json.dumps(matrix(topology, args.tag, args.cells)))
        elif args.cmd == "get":
            value = lookup(topology, args.cell, args.path)
            print(json.dumps(value) if isinstance(value, (dict, list)) else value)
        elif args.cmd == "render-env":
            sys.stdout.write(render_env(topology, args.cell))
        elif args.cmd == "render-data-env":
            sys.stdout.write(render_data_env(topology, args.cell))
        elif args.cmd == "allowed-sources":
            pick(topology, args.cell)
            print(
                "# the servers allowed to reach this data server: its own API server and nothing else"
            )
            allowed = pick(topology, args.cell)["data"]["allow_from"]
            if not isinstance(allowed, list):
                raise TopologyError(
                    "data.allow_from is `auto`: run this through deploy/bin/up.sh, which finds the API server's address and fills it in"
                )
            print("\n".join(allowed))
        elif args.cmd == "generated":
            pick(topology, args.cell)
            print(json.dumps(generated(args.cell)))
        elif args.cmd == "secrets":
            pick(topology, args.cell)
            names = API_SECRETS if args.side == "api" else DATA_SECRETS
            if args.side == "data" and pick(topology, args.cell)["data"].get("ssh_via"):
                names = [*names, *JUMP_SECRETS]
            gone = missing(names)
            print(json.dumps({"required": names, "missing": gone}))
            return 1 if gone else 0
    except TopologyError as error:
        print(f"topology: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
