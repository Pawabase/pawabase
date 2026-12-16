"""Reading a Supabase project.

What it needs:

* ``database_url`` (required): the project's Postgres connection string (Project settings → Database). Tables, keys,
  indexes, row level security, users and storage metadata are all read from it, read-only.
* ``project_url`` and ``service_role_key``: to download the files themselves (the database only knows their names).
* ``access_token``: a personal access token, to read the auth settings (sign-up, providers, password rules) from
  Supabase's Management API. Without it the settings are listed for the person to set.
* ``schemas``: the schemas to move (default ``public``).

Nothing in the source is changed.
"""

from __future__ import annotations

import base64
import json
import re
import uuid
from collections.abc import AsyncIterator
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import httpx

from pawabase_server.data.source import DataSource, DataSourceError
from pawabase_server.importer import fields as names
from pawabase_server.importer import keys
from pawabase_server.importer.model import (
    Bucket,
    Column,
    FileItem,
    OrgRecord,
    Rule,
    Snapshot,
    SourceError,
    Table,
    UserRecord,
)
from pawabase_server.importer.rules_sql import PgPolicy, table_rules

BATCH = 1000
MANAGEMENT_API = "https://api.supabase.com"
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_SCHEMA = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
#: Schemas Supabase owns: never moved as tables.
_SYSTEM_SCHEMAS = {
    "auth",
    "storage",
    "realtime",
    "supabase_functions",
    "extensions",
    "graphql",
    "graphql_public",
    "pgbouncer",
    "pgsodium",
    "pgsodium_masks",
    "vault",
    "net",
    "cron",
    "supabase_migrations",
    "_realtime",
    "_analytics",
}
#: Columns Supabase projects commonly keep their timestamps in.
_CREATED = ("created_at", "inserted_at", "createdAt")
_UPDATED = ("updated_at", "modified_at", "updatedAt")
#: Columns that, by name, usually say who owns a row.
_OWNER_NAMES = ("user_id", "owner_id", "author_id", "created_by", "profile_id")
#: ``app_metadata`` keys Supabase writes itself.
_SUPABASE_APP_KEYS = {"provider", "providers"}


def plain(value: Any) -> Any:
    """A value read by the driver as something JSON and Pawabase's encoders take."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Decimal):
        return (
            int(value)
            if value == value.to_integral_value() and abs(value) < 2**53
            else float(value)
        )
    if isinstance(value, (datetime, date)):
        return value
    if isinstance(value, time):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return base64.b64encode(bytes(value)).decode()
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    return str(value)


def _json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value) if value else None


def _ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _literal_list(values: list[str]) -> str:
    return ", ".join("'" + v.replace("'", "''") + "'" for v in values)


def database_url(raw: str) -> str:
    """The URL Pawabase's driver takes: ``postgres://`` and, for a Supabase host, TLS unless the URL already says."""
    url = (raw or "").strip()
    if not url:
        raise SourceError(
            "the database URL is required (Project settings → Database → Connection string)"
        )
    parts = urlsplit(url)
    if parts.scheme not in ("postgres", "postgresql"):
        raise SourceError("the database URL should start with postgres:// or postgresql://")
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    host = (parts.hostname or "").lower()
    if (
        host.endswith((".supabase.co", ".supabase.com"))
        and "ssl" not in query
        and "sslmode" not in query
    ):
        query["ssl"] = "require"
    return urlunsplit(parts._replace(scheme="postgres", query=urlencode(query)))


def project_ref(credentials: dict[str, Any]) -> str:
    """The project's reference (``abcd1234``), from the project URL or the database host or user."""
    for raw in (credentials.get("project_url"), credentials.get("database_url")):
        parts = urlsplit(str(raw or ""))
        host = parts.hostname or ""
        if m := re.match(r"^(?:db\.)?([a-z0-9]{20})\.supabase\.(?:co|com)$", host):
            return m.group(1)
        user = parts.username or ""
        if m := re.match(r"^postgres\.([a-z0-9]{20})$", user):  # the pooler: postgres.<ref>
            return m.group(1)
    return ""


class SupabaseSource:
    kind = "supabase"

    def __init__(self, credentials: dict[str, Any], *, env: str) -> None:
        self.env = env
        self.credentials = credentials
        self.url = database_url(str(credentials.get("database_url") or ""))
        self.project_url = str(credentials.get("project_url") or "").rstrip("/")
        self.service_key = str(credentials.get("service_role_key") or "")
        self.access_token = str(credentials.get("access_token") or "")
        schemas = credentials.get("schemas") or ["public"]
        bad = [s for s in schemas if not _SCHEMA.match(str(s)) or s in _SYSTEM_SCHEMAS]
        if bad:
            raise SourceError(f"these schemas can't be moved as tables: {', '.join(map(str, bad))}")
        self.schemas = [str(s) for s in schemas]
        self.db = DataSource(self.url, f"import-{uuid.uuid4().hex[:8]}")
        self._http: httpx.AsyncClient | None = None
        self._user_columns: set[str] | None = None
        self._identity_columns: set[str] | None = None

    # ── plumbing ────────────────────────────────────────────────────────

    async def fetch(self, sql: str, params: list[Any] | None = None) -> list[dict[str, Any]]:
        try:
            return await self.db.fetch(sql, params or [])
        except DataSourceError as exc:
            raise SourceError(
                str(exc).replace("environment database", "Supabase database")
            ) from exc

    def http(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                timeout=httpx.Timeout(60.0, connect=15.0), follow_redirects=True
            )
        return self._http

    async def close(self) -> None:
        if self._http is not None:
            await self._http.aclose()
        await self.db.close()

    async def _columns_of(self, schema: str, table: str) -> set[str]:
        rows = await self.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = $1 AND table_name = $2",
            [schema, table],
        )
        return {r["column_name"] for r in rows}

    async def _exists(self, schema: str, table: str) -> bool:
        rows = await self.fetch(
            "SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = $1 AND c.relname = $2",
            [schema, table],
        )
        return bool(rows)

    # ── reading the structure ───────────────────────────────────────────

    async def inspect(self) -> Snapshot:
        await self.fetch("SELECT 1")
        parts = urlsplit(self.url)
        label = (
            project_ref(self.credentials) or f"{parts.hostname}:{parts.port or 5432}{parts.path}"
        )
        snapshot = Snapshot(source="supabase", project=label)
        schemas = _literal_list(self.schemas)
        roles_exist = {
            r["rolname"]
            for r in await self.fetch(
                "SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')"
            )
        }
        grant_columns = ""
        if roles_exist == {"anon", "authenticated"}:
            grant_columns = ", " + ", ".join(
                f"has_table_privilege('{role}', c.oid, '{priv}') AS {role}_{priv.lower()}"
                for role in ("anon", "authenticated")
                for priv in ("SELECT", "INSERT", "UPDATE", "DELETE")
            )
        tables = await self.fetch(
            f"""SELECT n.nspname AS schema, c.relname AS name, c.relrowsecurity AS rls, obj_description(c.oid, 'pg_class') AS comment,
                       GREATEST(c.reltuples, -1)::bigint AS estimate{grant_columns}
                FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE c.relkind IN ('r', 'p') AND n.nspname IN ({schemas}) AND NOT c.relispartition
                ORDER BY n.nspname, c.relname"""
        )
        columns = await self.fetch(
            f"""SELECT n.nspname AS schema, c.relname AS table, a.attname AS name, a.attnum AS position,
                       t.typname AS udt, format_type(a.atttypid, a.atttypmod) AS formatted, NOT a.attnotnull AS nullable,
                       pg_get_expr(d.adbin, d.adrelid) AS default_sql, a.attidentity::text AS identity, a.attgenerated::text AS generated,
                       t.typtype::text AS typtype, et.typname AS element, et.typtype::text AS element_typtype,
                       col_description(c.oid, a.attnum) AS comment
                FROM pg_attribute a
                JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_type t ON t.oid = a.atttypid
                LEFT JOIN pg_type et ON et.oid = t.typelem AND t.typcategory = 'A'
                LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
                WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r', 'p') AND n.nspname IN ({schemas})
                ORDER BY n.nspname, c.relname, a.attnum"""
        )
        enums: dict[str, list[str]] = {}
        for row in await self.fetch(
            "SELECT t.typname AS name, e.enumlabel AS label FROM pg_type t JOIN pg_enum e ON e.enumtypid = t.oid "
            "ORDER BY t.typname, e.enumsortorder"
        ):
            enums.setdefault(row["name"], []).append(row["label"])
        constraints = await self.fetch(
            f"""SELECT n.nspname AS schema, c.relname AS table, con.conname AS name, con.contype::text AS kind,
                       ARRAY(SELECT a.attname FROM unnest(con.conkey) WITH ORDINALITY k(num, ord)
                             JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.num ORDER BY k.ord) AS columns,
                       fn.nspname AS ref_schema, fc.relname AS ref_table,
                       ARRAY(SELECT a.attname FROM unnest(con.confkey) WITH ORDINALITY k(num, ord)
                             JOIN pg_attribute a ON a.attrelid = con.confrelid AND a.attnum = k.num ORDER BY k.ord) AS ref_columns
                FROM pg_constraint con
                JOIN pg_class c ON c.oid = con.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
                LEFT JOIN pg_class fc ON fc.oid = con.confrelid LEFT JOIN pg_namespace fn ON fn.oid = fc.relnamespace
                WHERE n.nspname IN ({schemas}) AND con.contype IN ('p', 'u', 'f')"""
        )
        indexes = await self.fetch(
            f"""SELECT n.nspname AS schema, c.relname AS table, i.relname AS name, x.indisunique AS is_unique,
                       x.indisprimary AS is_primary, x.indexprs IS NOT NULL AS has_expressions,
                       pg_get_expr(x.indpred, x.indrelid) AS predicate, pg_get_indexdef(x.indexrelid) AS definition,
                       EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = x.indexrelid) AS from_constraint,
                       ARRAY(SELECT a.attname FROM unnest(x.indkey) WITH ORDINALITY k(num, ord)
                             JOIN pg_attribute a ON a.attrelid = x.indrelid AND a.attnum = k.num ORDER BY k.ord) AS columns,
                       am.amname AS method
                FROM pg_index x
                JOIN pg_class c ON c.oid = x.indrelid JOIN pg_namespace n ON n.oid = c.relnamespace
                JOIN pg_class i ON i.oid = x.indexrelid JOIN pg_am am ON am.oid = i.relam
                WHERE n.nspname IN ({schemas})"""
        )
        policies = await self.fetch(
            f"""SELECT schemaname AS schema, tablename AS table, policyname AS name, permissive, roles, cmd, qual, with_check
                FROM pg_policies WHERE schemaname IN ({schemas}) OR (schemaname = 'storage' AND tablename = 'objects')
                ORDER BY schemaname, tablename, policyname"""
        )
        realtime: set[tuple[str, str]] = set()
        if await self.fetch("SELECT 1 FROM pg_publication WHERE pubname = 'supabase_realtime'"):
            realtime = {
                (r["schema"], r["table"])
                for r in await self.fetch(
                    "SELECT schemaname AS schema, tablename AS table FROM pg_publication_tables WHERE pubname = 'supabase_realtime'"
                )
            }

        by_table: dict[tuple[str, str], dict[str, Any]] = {}
        for t in tables:
            by_table[(t["schema"], t["name"])] = {
                "row": t,
                "columns": [],
                "constraints": [],
                "indexes": [],
                "policies": [],
            }
        for c in columns:
            if (c["schema"], c["table"]) in by_table:
                by_table[(c["schema"], c["table"])]["columns"].append(c)
        for c in constraints:
            if (c["schema"], c["table"]) in by_table:
                by_table[(c["schema"], c["table"])]["constraints"].append(c)
        for i in indexes:
            if (i["schema"], i["table"]) in by_table:
                by_table[(i["schema"], i["table"])]["indexes"].append(i)
        storage_policies = []
        for p in policies:
            policy = PgPolicy(
                name=p["name"],
                command=str(p["cmd"] or "ALL"),
                permissive=str(p["permissive"] or "PERMISSIVE").upper() == "PERMISSIVE",
                roles=[str(r) for r in (_json(p["roles"]) or [])]
                if not isinstance(p["roles"], str) or p["roles"].startswith("[")
                else [r.strip() for r in p["roles"].strip("{}").split(",") if r.strip()],
                using=p["qual"],
                check=p["with_check"],
            )
            if p["schema"] == "storage":
                storage_policies.append(policy)
            elif (p["schema"], p["table"]) in by_table:
                by_table[(p["schema"], p["table"])]["policies"].append(policy)

        self._plan_tables(
            snapshot, by_table, enums, realtime, roles_exist == {"anon", "authenticated"}
        )
        await self._count_rows(snapshot)
        await self._note_unmoved(snapshot)
        await self._read_auth(snapshot)
        await self._read_storage(snapshot, storage_policies)
        return snapshot

    def _plan_tables(
        self,
        snapshot: Snapshot,
        by_table: dict[tuple[str, str], dict[str, Any]],
        enums: dict[str, list[str]],
        realtime: set[tuple[str, str]],
        has_grants: bool,
    ) -> None:
        taken: set[str] = set()
        planned: dict[tuple[str, str], Table] = {}
        user_keyed: set[tuple[str, str]] = set()
        # 1. names and keys
        for (schema, name), info in by_table.items():
            source_name = f"{schema}.{name}"
            resource = names.resource_name(
                name if schema == "public" else f"{schema}_{name}", taken
            )
            pk = next((c for c in info["constraints"] if c["kind"] == "p"), None)
            table = Table(
                source_name=source_name,
                name=resource,
                table=resource,
                description=(info["row"].get("comment") or "")[:500],
                realtime=(schema, name) in realtime,
                rows=max(int(info["row"].get("estimate") or 0), 0),
            )
            pk_columns = list(pk["columns"]) if pk else []
            by_name = {c["name"]: c for c in info["columns"]}
            if len(pk_columns) == 1:
                key = pk_columns[0]
                udt = str(by_name[key]["udt"]).lower()
                to_users = next(
                    (
                        c
                        for c in info["constraints"]
                        if c["kind"] == "f"
                        and list(c["columns"]) == [key]
                        and c["ref_schema"] == "auth"
                        and c["ref_table"] == "users"
                    ),
                    None,
                )
                if to_users is not None:
                    table.primary_key, table.keys, table.key_namespace = "id", "remap", "users"
                    table.legacy_type = "uuid"
                    user_keyed.add((schema, name))
                elif udt == "uuid":
                    table.primary_key, table.keys = key, "keep"
                else:
                    table.primary_key, table.keys = "id", "remap"
                    table.legacy_type = "integer" if udt in ("int2", "int4", "int8") else "string"
                table.source_key = [key]
            else:
                table.primary_key, table.keys = "id", "remap"
                table.keyless = not pk_columns
                table.source_key = list(pk_columns)
                snapshot.note(
                    "review",
                    "tables",
                    source_name,
                    "has no primary key: rows were numbered to give each a Pawabase id"
                    if not pk_columns
                    else f"has a key of several columns ({', '.join(pk_columns)}): each row gets a Pawabase id, and "
                    "the old key is kept in legacy_id as JSON",
                )
            planned[(schema, name)] = table

        # 2. columns, references and rules
        for (schema, name), info in by_table.items():
            table = planned[(schema, name)]
            source_key = table.source_key[0] if len(table.source_key) == 1 else None
            by_name = {c["name"]: c for c in info["columns"]}
            foreign = {
                c["columns"][0]: c
                for c in info["constraints"]
                if c["kind"] == "f" and len(c["columns"]) == 1
            }
            unique_single = {
                c["columns"][0]
                for c in info["constraints"]
                if c["kind"] == "u" and len(c["columns"]) == 1
            }
            # Who owns a row: pass the rules once without an owner to see which columns they compare with auth.uid().
            first = table_rules(info["policies"], rls_enabled=bool(info["row"]["rls"]))
            user_fk = {
                col
                for col, c in foreign.items()
                if c["ref_schema"] == "auth" and c["ref_table"] == "users"
            }
            owner = next((c for c in sorted(first.user_columns) if c in user_fk), None)
            owner = owner or next(iter(sorted(first.user_columns)), None)
            if owner is None:
                owner = next((c for c in _OWNER_NAMES if c in user_fk), None)
            if owner == source_key:
                owner = None  # a row keyed by its person: the key already is the user id
            grants = None
            if has_grants:
                row = info["row"]
                grants = {
                    role: {
                        p
                        for p in ("SELECT", "INSERT", "UPDATE", "DELETE")
                        if row.get(f"{role}_{p.lower()}")
                    }
                    for role in ("anon", "authenticated")
                }
            converted = table_rules(
                info["policies"],
                rls_enabled=bool(info["row"]["rls"]),
                grants=grants,
                owner_field=owner,
            )
            if not info["row"]["rls"] and (grants is None or grants["anon"]):
                snapshot.note(
                    "review",
                    "rules",
                    table.source_name,
                    "row level security was off, so anyone with your anon key could read and change it; it stays "
                    "open to everyone in Pawabase too. Tighten its rules in access.pwa",
                )
            for role in converted.roles:
                snapshot.roles.setdefault(role, "Was a role claim in Supabase (app_metadata.role)")
            table.rules = converted.rules
            for op, rule in converted.rules.items():
                if not rule.exact:
                    snapshot.note(
                        "review",
                        "rules",
                        f"{table.source_name} ({op})",
                        "part of this rule can't be checked by a Pawabase condition, so that part now refuses; "
                        f"finish it by hand. {rule.note}",
                        rule.source,
                    )

            field_names: set[str] = set()
            for col in info["columns"]:
                column_name = col["name"]
                if isinstance(source_key, str) and column_name == source_key:
                    continue
                if (
                    column_name in _CREATED
                    and table.created_column is None
                    and "timestamp" in str(col["udt"])
                ):
                    table.created_column = column_name
                    continue
                if (
                    column_name in _UPDATED
                    and table.updated_column is None
                    and "timestamp" in str(col["udt"])
                ):
                    table.updated_column = column_name
                    continue
                target_name = names.field_name(column_name)
                if (
                    target_name is None
                    or target_name in names.RESERVED
                    or target_name in field_names
                ):
                    target_name = names.safe_field_name(column_name, field_names)
                    snapshot.note(
                        "info",
                        "tables",
                        f"{table.source_name}.{column_name}",
                        f"renamed to {target_name}",
                    )
                field_names.add(target_name)
                udt = str(col["udt"]).lower()
                element = str(col.get("element") or "")
                labels = enums.get(element if udt.startswith("_") else udt)
                dims = None
                if udt == "vector" and (m := re.search(r"\((\d+)\)", str(col["formatted"]))):
                    dims = int(m.group(1))
                length = None
                if m := re.match(r"character varying\((\d+)\)", str(col["formatted"])):
                    length = int(m.group(1))
                spec, lost = names.pg_field(
                    target_name, udt, max_length=length, enum_labels=labels, vector_dims=dims
                )
                if spec is None:
                    snapshot.note(
                        "manual",
                        "tables",
                        f"{table.source_name}.{column_name}",
                        f"not copied: {lost}",
                    )
                    continue
                if lost:
                    snapshot.note("info", "tables", f"{table.source_name}.{column_name}", lost)
                column = Column(
                    name=target_name,
                    source=column_name if target_name != column_name else "",
                    source_type=str(col["formatted"]),
                    field=spec,
                    nullable=bool(col["nullable"]),
                )
                has_default, default = names.pg_default(col["default_sql"], spec["type"])
                if has_default and default is not None:
                    spec["default"] = default
                elif col["default_sql"] and not col["identity"]:
                    if "nextval(" in str(col["default_sql"]):
                        snapshot.note(
                            "review",
                            "tables",
                            f"{table.source_name}.{column_name}",
                            "counted up from a sequence; Pawabase won't fill it in for new rows",
                        )
                    elif column_name not in (table.created_column, table.updated_column):
                        snapshot.note(
                            "review",
                            "tables",
                            f"{table.source_name}.{column_name}",
                            f"its default ({col['default_sql']}) is worked out by Postgres; new rows won't get it",
                        )
                if col["generated"] == "s":
                    snapshot.note(
                        "review",
                        "tables",
                        f"{table.source_name}.{column_name}",
                        f"was generated ({col['default_sql']}); its values are copied, but new rows won't compute it",
                    )
                if (
                    not col["nullable"]
                    and not has_default
                    and not col["identity"]
                    and not col["generated"]
                ):
                    spec["required"] = True
                if column_name in unique_single:
                    spec["unique"] = True
                if col.get("comment"):
                    spec["description"] = str(col["comment"])[:300]
                fk = foreign.get(column_name)
                if fk is not None and fk["ref_schema"] == "auth" and fk["ref_table"] == "users":
                    column.holds = "user"
                elif fk is not None and (fk["ref_schema"], fk["ref_table"]) in planned:
                    target = planned[(fk["ref_schema"], fk["ref_table"])]
                    if target.keys == "remap":
                        column.holds, column.ref_table = "ref", target.source_name
                    table.relations.append(
                        {
                            "name": _relation_name(column_name, target.name, table),
                            "resource": target.name,
                            "field": target_name,
                            "type": "belongs_to",
                        }
                    )
                    target.relations.append(
                        {
                            "name": _relation_name(table.name, table.name, target),
                            "resource": table.name,
                            "field": target_name,
                            "type": "has_many",
                        }
                    )
                elif fk is not None:
                    snapshot.note(
                        "info",
                        "tables",
                        f"{table.source_name}.{column_name}",
                        f"pointed at {fk['ref_schema']}.{fk['ref_table']}, which isn't being moved; kept as a plain value",
                    )
                if (
                    column_name in converted.user_columns
                    or column_name in converted.user_list_columns
                ):
                    column.holds = "user"
                if column.holds in ("user", "ref"):
                    if spec["type"] == "array":
                        spec["items"] = {"type": "string"}
                    else:
                        spec["type"] = "string"
                        spec.pop("max_length", None)
                table.columns.append(column)
            if owner:
                owned = next((c for c in table.columns if c.read_from == owner), None)
                table.owner_field = owned.name if owned else None

            # indexes
            for index in info["indexes"]:
                if index["is_primary"] or index["from_constraint"]:
                    continue
                cols = list(index["columns"] or [])
                if index["has_expressions"] or not cols or index["predicate"]:
                    snapshot.note(
                        "manual",
                        "tables",
                        f"{table.source_name} index {index['name']}",
                        "an index on an expression or with a WHERE can't be declared; add it in Pawabase by hand",
                        str(index["definition"]),
                    )
                    continue
                mapped = []
                for c in cols:
                    if isinstance(source_key, str) and c == source_key:
                        mapped.append("legacy_id" if table.keys == "remap" else table.primary_key)
                        continue
                    found = next((x for x in table.columns if x.read_from == c), None)
                    if found is None:
                        mapped = []
                        break
                    mapped.append(found.name)
                if not mapped:
                    continue
                table.indexes.append(
                    {
                        "name": re.sub(r"[^A-Za-z0-9_]+", "_", str(index["name"]))[:55],
                        "columns": [{"name": m} for m in mapped],
                        "unique": bool(index["is_unique"]),
                    }
                )
            # multi-column unique constraints
            for con in info["constraints"]:
                if con["kind"] != "u" or len(con["columns"]) < 2:
                    continue
                mapped = [
                    next((x.name for x in table.columns if x.read_from == c), None)
                    for c in con["columns"]
                ]
                if all(mapped):
                    table.indexes.append(
                        {
                            "name": re.sub(r"[^A-Za-z0-9_]+", "_", str(con["name"]))[:55],
                            "columns": [{"name": m} for m in mapped],
                            "unique": True,
                        }
                    )
            snapshot.tables.append(table)

    async def _count_rows(self, snapshot: Snapshot) -> None:
        for table in snapshot.tables:
            if table.rows < 50_000:  # never analysed (-1 → 0), or small: count exactly
                schema, name = table.source_name.split(".", 1)
                rows = await self.fetch(
                    f"SELECT COUNT(*) AS n FROM {_ident(schema)}.{_ident(name)}"
                )
                table.rows = int(rows[0]["n"])

    async def _note_unmoved(self, snapshot: Snapshot) -> None:
        """Things Supabase has that this move does not carry, said once each."""
        schemas = _literal_list(self.schemas)
        for row in await self.fetch(
            f"""SELECT n.nspname AS schema, c.relname AS name, c.relkind::text AS kind FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind IN ('v', 'm') AND n.nspname IN ({schemas})"""
        ):
            snapshot.note(
                "manual",
                "other",
                f"{row['schema']}.{row['name']}",
                "a view isn't moved: make it a route with a flow, or a dashboard query",
            )
        functions = await self.fetch(
            f"""SELECT n.nspname AS schema, p.proname AS name FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
                WHERE n.nspname IN ({schemas})
                  AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.objid = p.oid AND d.deptype = 'e')"""
        )
        for row in functions:
            snapshot.note(
                "manual",
                "other",
                f"{row['schema']}.{row['name']}()",
                "a database function (or RPC) isn't moved: rebuild it as a flow behind a route",
            )
        for row in await self.fetch(
            f"""SELECT n.nspname AS schema, c.relname AS table, t.tgname AS name FROM pg_trigger t
                JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE NOT t.tgisinternal AND n.nspname IN ({schemas})"""
        ):
            snapshot.note(
                "manual",
                "other",
                f"{row['schema']}.{row['table']} trigger {row['name']}",
                "a trigger isn't moved: subscribe a flow to the table's events instead",
            )
        if await self._exists("supabase_functions", "hooks"):
            hooks = await self.fetch("SELECT COUNT(*) AS n FROM supabase_functions.hooks")
            if hooks and int(hooks[0]["n"]):
                snapshot.note(
                    "manual",
                    "other",
                    "database webhooks",
                    "database webhooks aren't moved: add a webhook on the table's events in Pawabase",
                )
        snapshot.note(
            "manual",
            "other",
            "edge functions",
            "Supabase Edge Functions live outside the database and aren't moved: rebuild each as a flow",
        )

    # ── auth ────────────────────────────────────────────────────────────

    async def _read_auth(self, snapshot: Snapshot) -> None:
        if not await self._exists("auth", "users"):
            snapshot.note("info", "users", "auth.users", "the database has no Supabase users table")
            return
        cols = self._user_columns = await self._columns_of("auth", "users")
        where = self._users_where(cols)
        snapshot.users = int(
            (await self.fetch(f"SELECT COUNT(*) AS n FROM auth.users {where}"))[0]["n"]
        )
        if "is_anonymous" in cols:
            anonymous = await self.fetch("SELECT COUNT(*) AS n FROM auth.users WHERE is_anonymous")
            if int(anonymous[0]["n"]):
                snapshot.note(
                    "info",
                    "users",
                    "anonymous sign-ins",
                    f"{anonymous[0]['n']} anonymous users weren't moved: they have nothing to sign in with again",
                )
        if not (self.access_token and project_ref(self.credentials)):
            snapshot.note(
                "manual",
                "auth",
                "auth settings",
                "no access token was given, so sign-up, providers and password rules weren't read from Supabase: "
                "set them in Auth settings (or start again with a personal access token)",
            )
            return
        ref = project_ref(self.credentials)
        try:
            response = await self.http().get(
                f"{MANAGEMENT_API}/v1/projects/{ref}/config/auth",
                headers={"Authorization": f"Bearer {self.access_token}"},
            )
        except httpx.HTTPError as exc:
            snapshot.note(
                "manual",
                "auth",
                "auth settings",
                f"Supabase's Management API couldn't be reached: {exc}",
            )
            return
        if response.status_code != 200:
            snapshot.note(
                "manual",
                "auth",
                "auth settings",
                f"Supabase's Management API answered {response.status_code}: check the access token can read project {ref}",
            )
            return
        settings, secrets, findings = auth_settings(response.json())
        snapshot.auth.update(settings)
        snapshot.secrets.update(secrets)
        for level, subject, message in findings:
            snapshot.note(level, "auth", subject, message)

    @staticmethod
    def _users_where(cols: set[str]) -> str:
        parts = []
        if "deleted_at" in cols:
            parts.append("deleted_at IS NULL")
        if "is_anonymous" in cols:
            parts.append("NOT COALESCE(is_anonymous, false)")
        return f"WHERE {' AND '.join(parts)}" if parts else ""

    async def users(self, snapshot: Snapshot) -> AsyncIterator[list[UserRecord]]:
        cols = self._user_columns or await self._columns_of("auth", "users")
        identity_cols = (
            await self._columns_of("auth", "identities")
            if await self._exists("auth", "identities")
            else set()
        )
        factor_cols = (
            await self._columns_of("auth", "mfa_factors")
            if await self._exists("auth", "mfa_factors")
            else set()
        )
        wanted = [
            c
            for c in (
                "id",
                "email",
                "phone",
                "encrypted_password",
                "email_confirmed_at",
                "confirmed_at",
                "raw_user_meta_data",
                "raw_app_meta_data",
                "created_at",
                "last_sign_in_at",
                "banned_until",
            )
            if c in cols
        ]
        base_where = self._users_where(cols)
        last = None
        while True:
            where = base_where
            params: list[Any] = []
            if last is not None:
                where = f"{where} {'AND' if where else 'WHERE'} id > $1"
                params = [last]
            rows = await self.fetch(
                f"SELECT {', '.join(wanted)} FROM auth.users {where} ORDER BY id LIMIT {BATCH}",
                params,
            )
            if not rows:
                return
            last = rows[-1]["id"]
            ids = [r["id"] for r in rows]
            identities: dict[str, list[dict[str, Any]]] = {}
            if identity_cols:
                subject = "provider_id" if "provider_id" in identity_cols else "id"
                for row in await self.fetch(
                    f"SELECT user_id, provider, {subject} AS subject, identity_data FROM auth.identities WHERE user_id = ANY($1::uuid[])",
                    [ids],
                ):
                    identities.setdefault(str(row["user_id"]), []).append(row)
            factors: dict[str, list[dict[str, Any]]] = {}
            if {"secret", "factor_type", "status"} <= factor_cols:
                for row in await self.fetch(
                    "SELECT user_id, friendly_name, secret, created_at FROM auth.mfa_factors "
                    "WHERE user_id = ANY($1::uuid[]) AND factor_type::text = 'totp' AND status::text = 'verified'",
                    [ids],
                ):
                    factors.setdefault(str(row["user_id"]), []).append(row)
            yield [self._user(r, identities, factors, snapshot) for r in rows]

    def _user(
        self,
        row: dict[str, Any],
        identities: dict[str, list[dict[str, Any]]],
        factors: dict[str, list[dict[str, Any]]],
        snapshot: Snapshot,
    ) -> UserRecord:
        source_id = str(row["id"])
        meta = _json(row.get("raw_user_meta_data")) or {}
        app = {
            k: v
            for k, v in (_json(row.get("raw_app_meta_data")) or {}).items()
            if k not in _SUPABASE_APP_KEYS
        }
        email = (row.get("email") or "").strip().lower()
        phone = (row.get("phone") or "").strip() or None
        if phone and not phone.startswith("+"):
            phone = f"+{phone}"
        if not email:
            # Pawabase accounts are addressed by email; a phone-only person keeps their phone to sign in with.
            email = f"{keys.user_id(self.env, source_id).lower()}@phone.invalid"
        roles = []
        for value in (app.get("role"), *(app.get("roles") or [])):
            if isinstance(value, str) and value in snapshot.roles:
                roles.append(value)
        banned = row.get("banned_until")
        disabled = isinstance(banned, datetime) and banned.timestamp() > datetime.now().timestamp()
        password = str(row.get("encrypted_password") or "")
        record = UserRecord(
            source_id=source_id,
            email=email,
            phone=phone,
            name=str(meta.get("full_name") or meta.get("name") or "")[:200],
            avatar_url=meta.get("avatar_url") or meta.get("picture"),
            password=password if password.startswith("$2") else "",
            email_verified_at=_iso(row.get("email_confirmed_at") or row.get("confirmed_at")),
            created_at=_iso(row.get("created_at")),
            last_login=_iso(row.get("last_sign_in_at")),
            disabled=disabled,
            user_metadata=plain(meta),
            app_metadata=plain({**app, "supabase_id": source_id}),
            roles=sorted(set(roles)),
        )
        for identity in identities.get(source_id, []):
            provider = str(identity["provider"])
            if provider in ("email", "phone"):
                continue
            data = _json(identity.get("identity_data")) or {}
            record.identities.append(
                {
                    "provider": provider,
                    "subject": str(identity["subject"] or data.get("sub") or ""),
                    "email": data.get("email"),
                    "email_verified": bool(data.get("email_verified")),
                }
            )
        for factor in factors.get(source_id, []):
            if factor.get("secret"):
                record.totp_secrets.append(
                    {
                        "secret": str(factor["secret"]),
                        "friendly_name": str(factor.get("friendly_name") or "Authenticator app")[
                            :100
                        ],
                        "confirmed_at": _iso(factor.get("created_at")),
                    }
                )
        return record

    async def organizations(self) -> list[OrgRecord]:
        return []  # Supabase has no teams of its own

    # ── rows ────────────────────────────────────────────────────────────

    async def rows(self, table: Table) -> AsyncIterator[list[dict[str, Any]]]:
        schema, name = table.source_name.split(".", 1)
        source = f"{_ident(schema)}.{_ident(name)}"
        key: Any = table.source_key[0] if len(table.source_key) == 1 else table.source_key
        if isinstance(key, str):
            last = None
            while True:
                where, params = ("", []) if last is None else (f"WHERE {_ident(key)} > $1", [last])
                rows = await self.fetch(
                    f"SELECT * FROM {source} {where} ORDER BY {_ident(key)} LIMIT {BATCH}", params
                )
                if not rows:
                    return
                last = rows[-1][key]
                yield [self._row(table, r, r[key]) for r in rows]
        # A key of several columns, or none: a stable order and pages by position.
        order = ", ".join(_ident(k) for k in key) if key else "ctid"
        offset = 0
        while True:
            rows = await self.fetch(
                f"SELECT * FROM {source} ORDER BY {order} LIMIT {BATCH} OFFSET {offset}"
            )
            if not rows:
                return
            out = []
            for i, r in enumerate(rows):
                old = json.dumps([plain(r[k]) for k in key], default=str) if key else offset + i + 1
                out.append(self._row(table, r, old))
            offset += len(rows)
            yield out

    @staticmethod
    def _row(table: Table, row: dict[str, Any], old_key: Any) -> dict[str, Any]:
        out = {k: plain(v) for k, v in row.items()}
        for column in table.columns:
            if column.field.get("type") == "json" and isinstance(out.get(column.read_from), str):
                out[column.read_from] = _json(out[column.read_from])
        out["__key__"] = plain(old_key)
        return out

    # ── storage ─────────────────────────────────────────────────────────

    async def _read_storage(self, snapshot: Snapshot, policies: list[PgPolicy]) -> None:
        if not await self._exists("storage", "buckets"):
            return
        bucket_cols = await self._columns_of("storage", "buckets")
        wanted = [
            c
            for c in ("id", "name", "public", "file_size_limit", "allowed_mime_types")
            if c in bucket_cols
        ]
        counts = {
            r["bucket_id"]: r
            for r in await self.fetch(
                "SELECT bucket_id, COUNT(*) AS n, COALESCE(SUM((metadata->>'size')::bigint), 0) AS bytes "
                "FROM storage.objects GROUP BY bucket_id"
            )
        }
        taken: set[str] = set()
        rls = await self.fetch(
            "SELECT c.relrowsecurity AS rls FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
            "WHERE n.nspname = 'storage' AND c.relname = 'objects'"
        )
        for row in await self.fetch(f"SELECT {', '.join(wanted)} FROM storage.buckets ORDER BY id"):
            source_id = str(row["id"])
            bucket = Bucket(
                source_name=source_id,
                name=names.bucket_name(str(row.get("name") or source_id), taken),
                public=bool(row.get("public")),
                max_bytes=int(row.get("file_size_limit") or 0),
                accepts=[str(m) for m in (row.get("allowed_mime_types") or [])],
                files=int(counts.get(source_id, {}).get("n") or 0),
                bytes=int(counts.get(source_id, {}).get("bytes") or 0),
            )
            converted = table_rules(
                policies, rls_enabled=bool(rls and rls[0]["rls"]), storage_bucket=source_id
            )
            for role in converted.roles:
                snapshot.roles.setdefault(role, "Was a role claim in Supabase (app_metadata.role)")
            r = converted.rules
            bucket.rules = {
                "read": Rule(True, True, "a public bucket") if bucket.public else r["get"],
                "list": r["list"],
                "write": r["create"],
                "update": r["update"],
                "delete": r["delete"],
            }
            for op, rule in bucket.rules.items():
                if not rule.exact:
                    snapshot.note(
                        "review",
                        "storage",
                        f"bucket {source_id} ({op})",
                        f"part of this rule can't be said as a bucket rule, so that part now refuses. {rule.note}",
                        rule.source,
                    )
            if bucket.name != source_id:
                snapshot.note(
                    "info", "storage", f"bucket {source_id}", f"named {bucket.name} in Pawabase"
                )
            snapshot.buckets.append(bucket)
        if snapshot.buckets and not (self.project_url and self.service_key):
            snapshot.note(
                "manual",
                "storage",
                "files",
                "the project URL and service role key weren't given, so buckets and rules are made but files "
                "can't be downloaded: add them and run the migration again",
            )

    async def files(
        self, bucket: Bucket, user_ids: dict[str, str]
    ) -> AsyncIterator[list[FileItem]]:
        last = ""
        while True:
            rows = await self.fetch(
                "SELECT name, metadata FROM storage.objects WHERE bucket_id = $1 AND name > $2 ORDER BY name "
                f"LIMIT {BATCH}",
                [bucket.source_name, last],
            )
            if not rows:
                return
            last = rows[-1]["name"]
            items = []
            for row in rows:
                meta = _json(row.get("metadata")) or {}
                key = str(row["name"])
                if key.endswith("/.emptyFolderPlaceholder"):
                    continue
                items.append(
                    FileItem(
                        key=key,
                        target_key=rewrite_key(key, user_ids),
                        size=int(meta.get("size") or meta.get("contentLength") or 0),
                        content_type=str(meta.get("mimetype") or meta.get("contentType") or ""),
                    )
                )
            yield items

    async def download(self, bucket: Bucket, item: FileItem) -> AsyncIterator[bytes]:
        if not (self.project_url and self.service_key):
            raise SourceError("the project URL and service role key are needed to download files")
        url = f"{self.project_url}/storage/v1/object/authenticated/{quote(bucket.source_name, safe='')}/{quote(item.key, safe='/')}"
        headers = {"Authorization": f"Bearer {self.service_key}", "apikey": self.service_key}
        async with self.http().stream("GET", url, headers=headers) as response:
            if response.status_code != 200:
                body = (await response.aread())[:200].decode(errors="replace")
                raise SourceError(
                    f"Supabase Storage answered {response.status_code} for {item.key}: {body}"
                )
            async for chunk in response.aiter_bytes(1 << 20):
                yield chunk


def rewrite_key(key: str, user_ids: dict[str, str]) -> str:
    """*key* with every folder that is a moved person's old id replaced by their Pawabase id (a ``{uid}/avatar.png`` layout
    keeps working with rules that compare a folder with the signed-in user)."""
    parts = key.split("/")
    return "/".join(user_ids.get(p.lower(), p) if _UUID.match(p) else p for p in parts)


def _relation_name(raw: str, fallback: str, table: Table) -> str:
    base = re.sub(r"_id$", "", raw) or fallback
    base = re.sub(r"[^a-z0-9_]+", "_", base.lower()).strip("_") or fallback
    taken = {r["name"] for r in table.relations} | {c.name for c in table.columns}
    name, n = base, 2
    while name in taken:
        name = f"{base}_{n}"
        n += 1
    return name


# ── auth settings ────────────────────────────────────────────────────────────

#: Supabase provider names -> Pawabase's, where they differ.
_PROVIDERS = {"azure": "microsoft", "linkedin_oidc": "linkedin"}


def auth_settings(
    config: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, str], list[tuple[str, str, str]]]:
    """Supabase's auth configuration (``GET /v1/projects/{ref}/config/auth``) as Pawabase ``auth`` settings, the secret
    values they refer to, and what couldn't be carried."""
    out: dict[str, Any] = {}
    secrets: dict[str, str] = {}
    notes: list[tuple[str, str, str]] = []
    if "disable_signup" in config and config["disable_signup"] is not None:
        out["signup_enabled"] = not bool(config["disable_signup"])
    if config.get("mailer_autoconfirm") is not None:
        out["require_email_verification"] = not bool(config["mailer_autoconfirm"])
    if isinstance(config.get("password_min_length"), int):
        out["password_min_length"] = max(6, int(config["password_min_length"]))
    required = str(config.get("password_required_characters") or "")
    if required:
        rules = {}
        if "abcdefghijklmnopqrstuvwxyz" in required and "ABCDEFGHIJKLMNOPQRSTUVWXYZ" in required:
            rules.update(lower=True, upper=True)
        if "0123456789" in required:
            rules["digit"] = True
        if "!@#$%^&*()" in required:
            rules["symbol"] = True
        if rules:
            out["password_rules"] = rules
    if config.get("site_url"):
        out["site_url"] = str(config["site_url"])
    if config.get("uri_allow_list"):
        out["redirect_urls"] = [
            u.strip() for u in str(config["uri_allow_list"]).split(",") if u.strip()
        ]
    if isinstance(config.get("jwt_exp"), int) and config["jwt_exp"] > 0:
        out["access_ttl"] = int(config["jwt_exp"])
    if config.get("external_email_magic_link_disabled") is not None:
        out["magic_link_enabled"] = not bool(config["external_email_magic_link_disabled"])
    if config.get("external_anonymous_users_enabled") is not None:
        out["anonymous_enabled"] = bool(config["external_anonymous_users_enabled"])
    if config.get("mfa_totp_enroll_enabled") is not None:
        out["mfa_enabled"] = bool(config["mfa_totp_enroll_enabled"])
    if config.get("sessions_single_per_user"):
        out["max_sessions"] = 1
    providers: dict[str, dict[str, Any]] = {}
    for key, value in config.items():
        m = re.match(r"^external_([a-z0-9_]+)_enabled$", key)
        if not m or not value:
            continue
        name = m.group(1)
        if name in ("email", "phone", "anonymous_users"):
            continue
        client_id = config.get(f"external_{name}_client_id")
        secret = config.get(f"external_{name}_secret")
        target = _PROVIDERS.get(name, name)
        if not client_id:
            notes.append(
                (
                    "manual",
                    f"{name} sign-in",
                    "on in Supabase, but no client id came back: set it up again",
                )
            )
            continue
        provider: dict[str, Any] = {"enabled": True, "client_id": str(client_id)}
        if secret and "*" not in str(secret):
            secrets[target] = str(secret)
        else:
            notes.append(
                (
                    "manual",
                    f"{target} sign-in",
                    "the client secret wasn't readable: paste it into the provider in Auth settings",
                )
            )
        providers[target] = provider
        notes.append(
            (
                "manual",
                f"{target} sign-in",
                "add Pawabase's callback address to the provider's allowed redirect URLs (Auth settings shows it)",
            )
        )
    if providers:
        out["providers"] = providers
    if config.get("external_phone_enabled"):
        notes.append(
            (
                "manual",
                "phone sign-in",
                "phone sign-in with codes isn't in Pawabase yet; people keep their phone number",
            )
        )
    if config.get("smtp_host"):
        notes.append(
            (
                "manual",
                "email sending",
                f"Supabase sent mail through {config['smtp_host']}: set that mail provider in Pawabase's Mail settings",
            )
        )
    if config.get("security_captcha_enabled"):
        notes.append(("manual", "captcha", "captcha was on: turn on Bot protection in Pawabase"))
    return out, secrets, notes
