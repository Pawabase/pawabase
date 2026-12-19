"""Backups: everything that makes up one environment, as a file you keep.

A backup holds:

* ``definitions``: every resource, policy, schema, transformer, flow, route, bucket, mail template, subscription, webhook, inbound hook,
  schedule and code file, read from the service that owns each (``CONTRACTS.md``);
* ``settings``: the environment's auth configuration and settings, from kessi's registry;
* ``users``: roles, users (with password hashes), their roles and permissions, linked identities, MFA factors, organizations and teams,
  from kessi's identity backup;
* ``data``: every row of every resource's table, from tablo.

It never holds API keys, secret values, stored files, sessions, logs or jobs. Ids are preserved so rows keep pointing at the users and
records they belonged to.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from tendo.container import Tendo
from tendo.platform.services import RESTORING, ServiceError

FORMAT = "pawabase.backup"
VERSION = 1
PARTS = ("definitions", "settings", "users", "data")
PAGE = 1000

#: A backup is one JSON document held in memory. Past this many rows, use the database backups instead.
MAX_ROWS = 250_000

#: Each kind of definition: who owns it, its path under ``/platform/v1/envs/{env}/``, and the field that names one.
KINDS: dict[str, tuple[str, str, str]] = {
    "resources": ("tablo", "resources", "name"),
    "routes": ("hustl", "routes", "name"),
    "flows": ("hustl", "flows", "name"),
    "schemas": ("tablo", "schemas", "name"),
    "transformers": ("tablo", "transformers", "name"),
    "policies": ("kessi", "policies", "name"),
    "buckets": ("binx", "buckets", "name"),
    "mail_templates": ("nesto", "mail-templates", "name"),
    "subscriptions": ("hustl", "subscriptions", "name"),
    "webhooks": ("hustl", "webhooks", "name"),
    "inbound_hooks": ("hustl", "inbound-hooks", "slug"),
    "schedules": ("hustl", "schedules", "name"),
}
#: What an owner keeps about a definition that is not part of it.
SKIP = {"id", "env", "environment_id", "created_at", "updated_at", "deleted_at", "received", "last_received_at", "last_run_at", "last_status", "run_count"}


class BackupError(Exception):
    """A backup that can't be made or applied, and why."""


def snapshot_checksum(snapshot: dict[str, Any]) -> str:
    encoded = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _checksum(document: dict[str, Any]) -> str:
    return snapshot_checksum({key: value for key, value in document.items() if key != "checksum"})


def parse_parts(value: str | list[str] | None) -> list[str]:
    if not value:
        return list(PARTS)
    items = value.split(",") if isinstance(value, str) else value
    wanted = [item.strip() for item in items if item.strip()]
    unknown = [item for item in wanted if item not in PARTS]
    if unknown:
        raise BackupError(f"unknown part {unknown[0]!r}; choose from {', '.join(PARTS)}")
    return [part for part in PARTS if part in wanted]


def _rows(answer: Any) -> list[dict[str, Any]]:
    return list(answer.get("data", []) if isinstance(answer, dict) else answer or [])


async def definitions(t: Tendo, env: str) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for kind, (owner, path, _) in KINDS.items():
        headers = RESTORING if kind == "resources" else None
        rows = _rows(await t.services.call(owner, "GET", f"/platform/v1/envs/{env}/{path}", env=env, headers=headers))
        out[kind] = [{key: value for key, value in row.items() if key not in SKIP} for row in rows]
    try:
        secrets = await t.services.call("hustl", "GET", "/internal/v1/hook-secrets", env=env, params={"env": env})
    except ServiceError as exc:
        if exc.status != 404:
            raise
        secrets = {}
    for row in out.get("webhooks") or []:
        if secret := (secrets.get("webhooks") or {}).get(row.get("name")):
            row["secret"] = secret
    for row in out.get("inbound_hooks") or []:
        if secret := (secrets.get("inbound_hooks") or {}).get(row.get("slug")):
            row["secret"] = secret
    try:
        out["code_files"] = _rows(await t.services.call("nesto", "GET", "/internal/v1/code-files", env=env, params={"env": env}))
    except ServiceError as exc:
        if exc.status != 404:
            raise
    return out


async def create_backup(t: Tendo, env: str, parts: list[str]) -> dict[str, Any]:
    environment = await t.services.environment(env)
    document: dict[str, Any] = {
        "format": FORMAT,
        "version": VERSION,
        "created_at": datetime.now(UTC).isoformat(),
        "source": {"env": env, "definitions_version": environment.get("version")},
        "parts": parts,
    }
    found = await definitions(t, env) if "definitions" in parts or "data" in parts else {}
    if "definitions" in parts:
        document["definitions"] = found
    if "settings" in parts:
        document["settings"] = {"auth": environment.get("auth") or {}, "settings": environment.get("settings") or {}}
    if "users" in parts:
        document["users"] = await t.services.call("kessi", "GET", f"/admin/v1/envs/{env}/backup", env=env)
    if "data" in parts:
        document["data"] = await _export_data(t, env, found.get("resources", []))
    try:
        secrets = sorted(row["name"] for row in _rows(await t.services.call("nesto", "GET", f"/platform/v1/envs/{env}/secrets", env=env)))
    except ServiceError:
        secrets = []
    document["not_included"] = {
        "secrets": secrets,
        "note": (
            "API keys, secret values, stored files, sessions, logs and jobs are not part of a "
            "backup. Recreate secrets and keys after restoring into a new installation."
        ),
    }
    document["checksum"] = _checksum(document)
    return document


async def _table(t: Tendo, env: str, name: str, *, limit: int | None = None) -> tuple[list[dict[str, Any]], int]:
    answer = await t.services.call(
        "tablo", "GET", f"/platform/v1/envs/{env}/resources/{name}/export", env=env,
        params={"limit": limit} if limit else None,
    )
    rows = _rows(answer)
    total = int(answer.get("total") or len(rows)) if isinstance(answer, dict) else len(rows)
    return rows, total


async def _export_data(t: Tendo, env: str, resources: list[dict[str, Any]]) -> dict[str, Any]:
    tables: dict[str, Any] = {}
    total = 0
    for resource in resources:
        try:
            rows, _ = await _table(t, env, resource["name"])
        except ServiceError:
            continue  # the table has not been created yet: nothing to back up
        total += len(rows)
        if total > MAX_ROWS:
            raise BackupError(f"more than {MAX_ROWS} rows; use the database backups instead")
        tables[resource["name"]] = rows
    return tables


def verify(document: dict[str, Any]) -> list[str]:
    """Check the envelope. Returns the parts the document contains."""
    if document.get("format") != FORMAT:
        raise BackupError("this is not a Pawabase backup (format is not pawabase.backup)")
    if not isinstance(document.get("version"), int) or document["version"] > VERSION:
        raise BackupError(f"unsupported backup version {document.get('version')!r}")
    stored = document.get("checksum")
    if stored and stored != _checksum(document):
        raise BackupError("the checksum does not match: the file was changed or is damaged")
    return [part for part in PARTS if part in document]


def summarise(document: dict[str, Any]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    if "definitions" in document:
        summary["definitions"] = {kind: len(items) for kind, items in document["definitions"].items()}
    if "settings" in document:
        summary["settings"] = sorted(document["settings"])
    if "users" in document:
        users = document["users"]
        summary["users"] = {"roles": len(users.get("roles", [])), "users": len(users.get("users", [])), "organizations": len(users.get("orgs", []))}
    if "data" in document:
        summary["data"] = {name: len(rows) for name, rows in document["data"].items()}
    return summary


async def summarise_current(t: Tendo, env: str) -> dict[str, Any]:
    """What the environment holds right now, shaped like :func:`summarise`, so a restore can show "in the backup" beside "now"."""
    found = await definitions(t, env)
    summary: dict[str, Any] = {"definitions": {kind: len(items) for kind, items in found.items()}, "settings": sorted({"auth", "settings"})}
    tables: dict[str, int] = {}
    for resource in found.get("resources", []):
        try:
            _, total = await _table(t, env, resource["name"], limit=1)
        except ServiceError:
            continue  # the table does not exist yet: nothing there
        tables[resource["name"]] = total
    summary["data"] = tables
    users = await t.services.call("kessi", "GET", f"/admin/v1/envs/{env}/backup", env=env)
    summary["users"] = {"roles": len(users.get("roles", [])), "users": len(users.get("users", [])), "organizations": len(users.get("orgs", []))}
    return summary


async def restore_backup(t: Tendo, env: str, document: dict[str, Any], parts: list[str], *, replace: bool) -> dict[str, Any]:
    report: dict[str, Any] = {"restored": parts, "strategy": "replace" if replace else "merge", "warnings": []}
    if "definitions" in parts:
        report["definitions"] = await _restore_definitions(t, env, document["definitions"], replace)
    if "settings" in parts:
        incoming = document["settings"]
        auth, settings = incoming.get("auth", {}), incoming.get("settings", {})
        environment = await t.services.environment(env)
        if replace:  # auth is merged by the registry: name the keys that go
            auth = {**{key: None for key in environment.get("auth") or {}}, **auth}
        else:
            settings = {**(environment.get("settings") or {}), **settings}
        await t.services.update_environment(env, auth=auth, settings=settings)
        report["settings"] = sorted(incoming)
    if "users" in parts:
        try:
            result = await t.services.call("kessi", "POST", f"/admin/v1/envs/{env}/restore", env=env, json={"identities": document["users"], "replace": replace})
        except ServiceError as exc:
            if exc.status == 422:
                raise BackupError(f"users: {exc.reason}") from exc
            raise
        report["users"] = result
        report["warnings"].extend(result.get("warnings", []))
    if "data" in parts:
        report["data"] = await _restore_data(t, env, document["data"], replace, report["warnings"])
    return report


async def _restore_definitions(t: Tendo, env: str, definitions: dict[str, list[dict[str, Any]]], replace: bool) -> dict[str, int]:
    counts: dict[str, int] = {}
    for kind, (owner, path, natural) in KINDS.items():
        if kind not in definitions:
            continue
        items = definitions[kind]
        base = f"/platform/v1/envs/{env}/{path}"
        if replace:
            keep = {item.get(natural) for item in items}
            for row in _rows(await t.services.call(owner, "GET", base, env=env)):
                if row.get(natural) not in keep:
                    await t.services.call(owner, "DELETE", f"{base}/{row[natural]}", env=env)
        for source in items:
            body = {key: value for key, value in source.items() if key not in SKIP}
            try:
                await t.services.call(owner, "POST", base, env=env, json=body, headers=RESTORING)
            except ServiceError as exc:
                if exc.status != 409:
                    raise
                await t.services.call(owner, "PUT", f"{base}/{body[natural]}", env=env, json=body, headers=RESTORING)
        counts[kind] = len(items)
    if "code_files" in definitions:
        await t.services.call("nesto", "PUT", "/internal/v1/code-files", env=env, json={"data": definitions["code_files"], "replace": replace})
        counts["code_files"] = len(definitions["code_files"])
    return counts


async def _restore_data(t: Tendo, env: str, data: dict[str, list[dict[str, Any]]], replace: bool, warnings: list[str]) -> dict[str, int]:
    known = {row["name"] for row in _rows(await t.services.call("tablo", "GET", f"/platform/v1/envs/{env}/resources", env=env, headers=RESTORING))}
    counts: dict[str, int] = {}
    for name, rows in data.items():
        if name not in known:
            warnings.append(f"data for {name!r} was skipped: the environment has no such resource")
            continue
        if not rows:
            counts[name] = 0
            continue
        for start in range(0, len(rows), 2000):
            chunk = rows[start : start + 2000]
            answer = await t.services.call(
                "tablo", "POST", f"/platform/v1/envs/{env}/resources/{name}/import", env=env, headers=RESTORING,
                json={"rows": chunk, "mode": "upsert"},
            )  # fmt: skip
            warnings.extend((answer or {}).get("warnings", []))
            warnings.extend(f"{name}: {err}" for err in (answer or {}).get("errors", [])[:20])
        counts[name] = len(rows)
    return counts
