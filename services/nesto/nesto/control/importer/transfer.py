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
from urllib.parse import quote

from sillo.storage.paths import normalise

from nesto.control.importer import keys
from nesto.control.importer.model import (
    Bucket,
    FileItem,
    Snapshot,
    Source,
    SourceError,
    Table,
    UserRecord,
)
from nesto.control.services import ServiceError, services_of

#: kessi's identities backup format, which its restore route takes.
IDENTITIES_FORMAT = 1
#: tablo writes the rows exactly as given: ids, timestamps, no defaults or events.
AS_GIVEN = {"x-pawabase-origin": "restore"}

logger = logging.getLogger("pawabase.importer")

USER_BATCH = 200
#: Most rows in one import (tablo takes 2000).
IMPORT_BATCH = 2000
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
    n: Any, env: str, source: Source, snapshot: Snapshot, report: Report, people: People
) -> dict[str, Any]:
    """People go to kessi as an identities backup without ``replace``: matched by email, so an account already there is updated."""
    services = services_of(n)
    done: dict[str, Any] = {"created": 0, "updated": 0, "warnings": []}
    seen = 0
    async for batch in source.users(snapshot):
        document = {
            "format": IDENTITIES_FORMAT,
            "roles": [],
            "users": [_user_entry(n, env, record) for record in batch],
            "orgs": [],
        }
        result = await services.call(
            "POST", f"/admin/v1/envs/{env}/restore", env=env, service="kessi", json={"identities": _plain(document), "replace": False}
        )
        done["created"] += result["users"]["created"]
        done["updated"] += result["users"]["updated"]
        done["warnings"].extend(result["warnings"][:20])
        for record in batch:
            people.known.add(record.source_id)
            wanted = keys.user_id(env, record.source_id)
            real = await _user_id(n, env, record.email)
            if real and real != wanted:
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


async def _user_id(n: Any, env: str, email: str) -> str | None:
    answer = await services_of(n).call("GET", f"/admin/v1/envs/{env}/users", env=env, service="kessi", params={"search": email, "limit": 5})
    rows = answer.get("data") if isinstance(answer, dict) else answer
    return next((str(row["id"]) for row in rows or [] if str(row.get("email", "")).lower() == email.lower()), None)


def _plain(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def _user_entry(n: Any, env: str, record: UserRecord) -> dict[str, Any]:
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
                "secret_ciphertext": n.keys.box.seal(f["secret"]),
                "confirmed_at": f.get("confirmed_at"),
                "friendly_name": f.get("friendly_name") or "Authenticator app",
            }
            for f in record.totp_secrets
        ],
        "recovery_codes": [],
    }


async def copy_organizations(n: Any, env: str, source: Source, people: People) -> dict[str, Any]:
    """Organizations and their members, through kessi's restore (matched by slug)."""
    orgs = []
    members = 0
    for org in await source.organizations():
        joined = [
            {"user_id": people.id_for(m["user_id"]), "role": m.get("role", "member")} for m in org.members if m["user_id"] in people.known
        ]
        members += len(joined)
        orgs.append({"slug": org.slug, "name": org.name, "metadata": org.metadata, "members": joined, "teams": []})
    if orgs:
        document = {"format": IDENTITIES_FORMAT, "roles": [], "users": [], "orgs": orgs}
        await services_of(n).call("POST", f"/admin/v1/envs/{env}/restore", env=env, service="kessi", json={"identities": _plain(document), "replace": False})
    return {"organizations": len(orgs), "members": members}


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
        self, env: str, table: Table, spec: Spec, tables: dict[str, Table], people: People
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


@dataclass
class Spec:
    """What the deployed definition says about its table."""

    name: str
    primary_key: str
    field_map: dict[str, dict[str, Any]]

    @classmethod
    def of(cls, definition: dict[str, Any]) -> Spec:
        key = definition.get("primary_key") or "id"
        fields = {f["name"]: f for f in definition.get("fields") or [] if isinstance(f, dict) and f.get("name")}
        fields.setdefault(key, {"name": key, "type": "string"})
        if definition.get("timestamps", True):
            fields.setdefault("created_at", {"name": "created_at", "type": "datetime"})
            fields.setdefault("updated_at", {"name": "updated_at", "type": "datetime"})
        return cls(definition["name"], key, fields)


async def _insert(n: Any, env: str, spec: Spec, rows: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
    """Rows through tablo, written as given. A row whose key is already there is skipped, as before."""
    answer = await services_of(n).call(
        "POST",
        f"/platform/v1/envs/{env}/resources/{spec.name}/import",
        env=env,
        headers=AS_GIVEN,
        json={"rows": _plain(rows), "mode": "insert", "emit_events": False},
    )
    errors = [e for e in answer.get("errors") or [] if "duplicate" not in str(e.get("error", "")).lower()]
    return int(answer.get("created") or 0), errors


async def copy_table(
    n: Any,
    env: str,
    source: Source,
    table: Table,
    tables: dict[str, Table],
    people: People,
    report: Report,
) -> dict[str, Any]:
    try:
        definition = await services_of(n).call("GET", f"/platform/v1/envs/{env}/resources/{table.name}", env=env)
    except ServiceError as exc:
        if exc.status == 404:
            return {"table": table.name, "status": "its definition isn't deployed", "copied": 0}
        raise
    spec = Spec.of(definition)
    shaper = RowShaper(env, table, spec, tables, people)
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
                out = shaper.shape(row)
                shaped.append({c: v for c, v in out.items() if c in spec.field_map or c == spec.primary_key})
            except (ValueError, TypeError, KeyError) as exc:
                _fail(result, row.get("__key__"), exc)
        for start in range(0, len(shaped), IMPORT_BATCH):
            chunk = shaped[start : start + IMPORT_BATCH]
            copied, errors = await _insert(n, env, spec, chunk)
            result["copied"] += copied
            for error in errors:
                index = int(error.get("row") or 1) - 1
                key = chunk[index].get(spec.primary_key) if 0 <= index < len(chunk) else None
                _fail(result, key, Exception(str(error.get("error"))))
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
    n: Any, env: str, source: Source, bucket: Bucket, people: People, report: Report
) -> dict[str, Any]:
    """Files go to binx, each streamed from the source. One already there is skipped."""
    services = services_of(n)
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
            path = f"/storage/v1/object/{quote(bucket.name, safe='')}/{quote(key, safe='/')}"
            try:
                if (await services.send("HEAD", path, env=env, service="binx")).status_code == 200:
                    result["skipped"] += 1
                    continue
                headers = {"content-type": item.content_type or "application/octet-stream", "x-upsert": "true"}
                await services.call("PUT", path, env=env, service="binx", headers=headers, content=_stream(source, bucket, item))
                result["copied"] += 1
            except (SourceError, ServiceError, OSError) as exc:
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
