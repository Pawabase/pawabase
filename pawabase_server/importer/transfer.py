"""Copying a source project's people, rows and files into an environment whose definitions are already deployed.

Every step can be run again: users are matched by email, rows and files by key, and new keys are a pure function of the
old ones (``keys.py``), so a second run fills in what the first didn't reach and changes nothing else. Rows are written
straight to the table (no events, webhooks or flows fire for history being moved in).
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sillo.storage.paths import normalise
from tortoise.exceptions import IntegrityError

from pawabase_server.core.records import upsert
from pawabase_server.data.source import DataSource
from pawabase_server.data.sql import decode_value, encode_value, quote
from pawabase_server.data.store import ResourceSpec
from pawabase_server.db.models import AuthUser, Membership, Organization, Resource
from pawabase_server.identity import backup as identity_backup
from pawabase_server.importer import keys
from pawabase_server.importer.model import (
    Bucket,
    FileItem,
    Snapshot,
    Source,
    SourceError,
    Table,
    UserRecord,
)

logger = logging.getLogger("pawabase.importer")

USER_BATCH = 200
#: Most bound values in one INSERT (Postgres allows 32767).
MAX_PARAMS = 30000
#: Row failures kept per table, to show.
MAX_ERRORS = 20

Report = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass
class People:
    """Who was moved: the source's ids and, where an account already existed with that email, the id it really has."""

    env: str
    known: set[str] = field(default_factory=set)
    #: Old id -> Pawabase id, only where it isn't ``keys.user_id(env, old)`` (the account was already there).
    exceptions: dict[str, str] = field(default_factory=dict)

    def id_for(self, old: Any) -> str:
        text = str(old)
        return self.exceptions.get(text) or keys.user_id(self.env, text)

    def rewrite(self, value: Any) -> Any:
        """A user id moved over; anything else (someone not moved, a value that isn't an id) as it was."""
        if isinstance(value, str) and value in self.known:
            return self.id_for(value)
        return value

    def folder_map(self) -> dict[str, str]:
        return {old.lower(): self.id_for(old) for old in self.known}


def _username(record: UserRecord) -> str:
    local = re.sub(r"[^a-z0-9_.-]+", "", record.email.split("@", 1)[0].lower())[:40] or "user"
    return f"{local}-{keys.user_id('u', record.source_id)[-6:].lower()}"


# ── people ───────────────────────────────────────────────────────────────────


async def copy_users(
    platform: Any, env: str, source: Source, snapshot: Snapshot, report: Report, people: People
) -> dict[str, Any]:
    done = {"created": 0, "updated": 0, "warnings": []}
    seen = 0
    async for batch in source.users(snapshot):
        document = {
            "format": identity_backup.FORMAT,
            "roles": [],
            "users": [_user_entry(platform, env, record) for record in batch],
            "orgs": [],
        }
        result = await identity_backup.restore_identities(env, document, replace=False)
        done["created"] += result["users"]["created"]
        done["updated"] += result["users"]["updated"]
        done["warnings"].extend(result["warnings"][:20])
        wanted = {record.email: keys.user_id(env, record.source_id) for record in batch}
        actual = {
            row["email"]: row["id"]
            for row in await AuthUser.filter(env=env, email__in=list(wanted)).values("id", "email")
        }
        for record in batch:
            people.known.add(record.source_id)
            real = actual.get(record.email)
            if real and real != wanted[record.email]:
                people.exceptions[record.source_id] = real
        seen += len(batch)
        await report("users", {"done": seen, "total": snapshot.users})
    if people.exceptions:
        done["warnings"].insert(
            0,
            f"{len(people.exceptions)} people matched an account that was already in the environment (same email): "
            "those accounts were updated, and their rows point at the existing account",
        )
    return done


def _user_entry(platform: Any, env: str, record: UserRecord) -> dict[str, Any]:
    return {
        "id": keys.user_id(env, record.source_id),
        "email": record.email,
        "username": _username(record),
        "name": record.name,
        "avatar_url": record.avatar_url,
        "phone": record.phone,
        "password": record.password,
        "is_active": True,
        "email_verified_at": record.email_verified_at,
        "last_login": record.last_login,
        "user_metadata": record.user_metadata,
        "app_metadata": record.app_metadata,
        "disabled_at": datetime.now(UTC).isoformat() if record.disabled else None,
        "mfa_enabled": bool(record.totp_secrets),
        "roles": record.roles,
        "permissions": [],
        "identities": record.identities,
        "mfa_factors": [
            {
                "kind": "totp",
                "secret_ciphertext": platform.box.seal(f["secret"]),
                "confirmed_at": f.get("confirmed_at"),
                "friendly_name": f.get("friendly_name") or "Authenticator app",
            }
            for f in record.totp_secrets
        ],
        "recovery_codes": [],
    }


async def copy_organizations(env: str, source: Source, people: People) -> dict[str, Any]:
    made = 0
    members = 0
    for org in await source.organizations():
        row, _ = await upsert(
            Organization,
            env=env,
            slug=org.slug,
            defaults={"name": org.name, "metadata": org.metadata},
        )
        made += 1
        for member in org.members:
            if member["user_id"] not in people.known:
                continue
            user_id = people.id_for(member["user_id"])
            try:
                await upsert(
                    Membership,
                    organization=row,
                    user_id=user_id,
                    defaults={"role": member.get("role", "member")},
                )
                members += 1
            except IntegrityError:
                logger.warning("membership of %s in %s was not made", user_id, org.slug)
    return {"organizations": made, "members": members}


# ── rows ─────────────────────────────────────────────────────────────────────

_TEXT_TYPES = {"string", "text", "email", "url"}


def _ref_id(value: Any) -> Any:
    """An Appwrite relationship value (a whole document, or its id) as its id."""
    if isinstance(value, dict):
        return value.get("$id") or value.get("id")
    return value


class RowShaper:
    """Turns a source row into the Pawabase row: keys made, references rewritten, values in the field's type."""

    def __init__(
        self, env: str, table: Table, spec: ResourceSpec, tables: dict[str, Table], people: People
    ) -> None:
        self.env = env
        self.table = table
        self.spec = spec
        self.tables = tables
        self.people = people
        self.now = datetime.now(UTC)

    def key(self, old: Any) -> Any:
        if self.table.keys == "keep":
            return old
        if self.table.namespace == "users":
            return self.people.id_for(old)
        return keys.mapped_id(self.env, self.table.namespace, old)

    def ref(self, column_table: str, value: Any) -> Any:
        value = _ref_id(value)
        if value is None:
            return None
        target = self.tables.get(column_table)
        if target is None or target.keys == "keep":
            return value
        if target.namespace == "users":
            return self.people.id_for(value) if str(value) in self.people.known else value
        return keys.mapped_id(self.env, target.namespace, value)

    def value(self, column: Any, raw: Any) -> Any:
        if raw is None:
            return None
        if column.shape == "ids" or (
            column.field.get("type") == "array" and column.holds != "plain"
        ):
            items = raw if isinstance(raw, list) else [raw]
            if column.holds == "ref":
                return [self.ref(column.ref_table, item) for item in items]
            if column.holds == "user":
                return [self.people.rewrite(str(_ref_id(item))) for item in items]
            return items
        if column.holds == "ref":
            return self.ref(column.ref_table, raw)
        if column.holds == "user":
            return self.people.rewrite(str(_ref_id(raw)))
        kind = column.field.get("type")
        if kind in _TEXT_TYPES and not isinstance(raw, str):
            return json.dumps(raw) if isinstance(raw, (dict, list)) else str(raw)
        return raw

    def shape(self, row: dict[str, Any]) -> dict[str, Any]:
        old = row["__key__"]
        out: dict[str, Any] = {self.spec.primary_key: self.key(old)}
        if self.table.keys == "remap" and not self.table.keyless:
            out["legacy_id"] = old
        for column in self.table.columns:
            out[column.name] = self.value(column, row.get(column.read_from))
        created = row.get(self.table.created_column) if self.table.created_column else None
        updated = row.get(self.table.updated_column) if self.table.updated_column else None
        out["created_at"] = created or self.now
        out["updated_at"] = updated or created or self.now
        return out


def _placeholder(dialect: str, index: int) -> str:
    return f"${index}" if dialect == "postgres" else "?"


async def _insert(
    target: DataSource, spec: ResourceSpec, columns: list[str], rows: list[list[Any]]
) -> int:
    marks, params, n = [], [], 1
    for row in rows:
        group = []
        for value in row:
            group.append(_placeholder(target.dialect, n))
            params.append(value)
            n += 1
        marks.append(f"({', '.join(group)})")
    names = ", ".join(quote(target.dialect, c) for c in columns)
    sql = (
        f"INSERT INTO {quote(target.dialect, spec.table)} ({names}) VALUES {', '.join(marks)} "
        "ON CONFLICT DO NOTHING"
    )
    return int(await target.execute(sql, params) or 0)


async def copy_table(
    env: str,
    source: Source,
    target: DataSource,
    table: Table,
    tables: dict[str, Table],
    people: People,
    report: Report,
) -> dict[str, Any]:
    resource = await Resource.get_or_none(environment__name=env, name=table.name)
    if resource is None:
        return {"table": table.name, "status": "its definition isn't deployed", "copied": 0}
    spec = ResourceSpec.from_model(resource)
    shaper = RowShaper(env, table, spec, tables, people)
    columns: list[str] | None = None
    result: dict[str, Any] = {
        "table": table.name,
        "read": 0,
        "copied": 0,
        "failed": 0,
        "errors": [],
    }
    async for batch in source.rows(table):
        shaped = []
        for row in batch:
            try:
                shaped.append(shaper.shape(row))
            except (ValueError, TypeError, KeyError) as exc:
                _fail(result, row.get("__key__"), exc)
        if not shaped:
            continue
        if columns is None:
            columns = [c for c in shaped[0] if c in spec.field_map]
        encoded = []
        for row in shaped:
            try:
                encoded.append(
                    [
                        encode_value(
                            target.dialect,
                            spec.field_map[c],
                            decode_value(spec.field_map[c], row.get(c)),
                        )
                        for c in columns
                    ]
                )
            except (ValueError, TypeError) as exc:
                _fail(result, row.get(spec.primary_key), exc)
        size = max(1, MAX_PARAMS // max(1, len(columns)))
        for start in range(0, len(encoded), size):
            chunk = encoded[start : start + size]
            try:
                result["copied"] += await _insert(target, spec, columns, chunk)
            except Exception:  # noqa: BLE001 - one bad row must not lose the batch: try them one by one
                for one in chunk:
                    try:
                        result["copied"] += await _insert(target, spec, columns, [one])
                    except Exception as exc:  # noqa: BLE001 - the database's reason is the useful part
                        _fail(result, one[columns.index(spec.primary_key)], exc)
        result["read"] += len(batch)
        await report(f"rows:{table.name}", {"done": result["read"], "total": table.rows})
    result["status"] = "copied" if not result["failed"] else "copied with failures"
    return result


def _fail(result: dict[str, Any], key: Any, exc: Exception) -> None:
    result["failed"] += 1
    if len(result["errors"]) < MAX_ERRORS:
        result["errors"].append(f"{key}: {str(exc).splitlines()[0][:300]}")


# ── files ────────────────────────────────────────────────────────────────────


async def copy_bucket(
    platform: Any, env: str, source: Source, bucket: Bucket, people: People, report: Report
) -> dict[str, Any]:
    state = await platform.state(env)
    driver = platform.storage.driver(state, bucket.name)
    result: dict[str, Any] = {
        "bucket": bucket.name,
        "copied": 0,
        "skipped": 0,
        "failed": 0,
        "errors": [],
    }
    folders = people.folder_map()
    seen = 0
    async for items in source.files(bucket, folders):
        for item in items:
            seen += 1
            try:
                key = normalise(item.target_key)
            except Exception as exc:  # noqa: BLE001 - an unusable name is reported, not fatal
                _fail(result, item.key, exc)
                continue
            try:
                if await driver.exists(key):
                    result["skipped"] += 1
                    continue
                await driver.write(
                    key, _stream(source, bucket, item), content_type=item.content_type or ""
                )
                result["copied"] += 1
            except (SourceError, OSError) as exc:
                _fail(result, item.key, exc)
            except Exception as exc:  # noqa: BLE001 - the store's own errors vary by driver
                _fail(result, item.key, exc)
        await report(f"files:{bucket.name}", {"done": seen, "total": bucket.files})
    return result


async def _stream(source: Source, bucket: Bucket, item: FileItem) -> AsyncIterator[bytes]:
    async for chunk in source.download(bucket, item):
        yield chunk


# ── settings a deploy can't carry ────────────────────────────────────────────


async def apply_secrets(api: Any, secrets: dict[str, str]) -> list[str]:
    """OAuth client secrets: kept as environment secrets and named by the providers (code never holds a credential)."""
    if not secrets:
        return []
    environment = await api.call("GET", "")
    auth = dict((environment or {}).get("auth") or {})
    providers = dict(auth.get("providers") or {})
    done = []
    for provider, value in secrets.items():
        name = re.sub(r"[^A-Z0-9_]+", "_", f"{provider.upper()}_CLIENT_SECRET")
        await api.call(
            "PUT",
            f"secrets/{name}",
            {"value": value, "description": f"{provider} sign-in, moved in"},
        )
        providers[provider] = {
            **(providers.get(provider) or {}),
            "client_secret": f"secret://{name}",
        }
        done.append(provider)
    await api.call("PATCH", "", {"auth": {**auth, "providers": providers}})
    return done
