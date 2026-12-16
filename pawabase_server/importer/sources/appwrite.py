"""Reading an Appwrite project through its server API.

What it needs: the ``endpoint`` (``https://cloud.appwrite.io/v1``, or a self-hosted server's ``/v1``), the
``project_id``, and an ``api_key`` with these scopes: ``databases.read``, ``collections.read`` (``tables.read``),
``documents.read`` (``rows.read``), ``users.read``, ``teams.read``, ``buckets.read``, ``files.read``.

Appwrite's own fields are read defensively (``.get`` with a fallback): its response shapes changed across versions
(collections became tables, attributes columns), and this reader has been checked against the documented shapes, not
against every server version.

Nothing in the source is changed.
"""

from __future__ import annotations

import json
import mimetypes
import re
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import quote

import httpx

from pawabase_server.importer import fields as names
from pawabase_server.importer import keys, passwords
from pawabase_server.importer.model import (
    Bucket,
    Column,
    FileItem,
    OrgRecord,
    Snapshot,
    SourceError,
    Table,
    UserRecord,
)
from pawabase_server.importer.rules_appwrite import (
    Directory,
    acl_lists,
    bucket_rules,
    collection_rules,
)

PAGE = 100
#: String attributes that, by name, hold a user's id: their values are rewritten to Pawabase ids when they match a user.
_USER_KEY = re.compile(r"^(user|owner|author|creator|created_?by|uploader|member)(_?id)?$", re.I)


class AppwriteSource:
    kind = "appwrite"

    def __init__(self, credentials: dict[str, Any], *, env: str) -> None:
        self.env = env
        endpoint = str(credentials.get("endpoint") or "").strip().rstrip("/")
        if not endpoint.startswith(("http://", "https://")):
            raise SourceError("the endpoint should look like https://cloud.appwrite.io/v1")
        if not endpoint.endswith("/v1"):
            endpoint = f"{endpoint}/v1"
        self.endpoint = endpoint
        self.project = str(credentials.get("project_id") or "").strip()
        self.key = str(credentials.get("api_key") or "").strip()
        if not self.project or not self.key:
            raise SourceError("the project id and an API key are required")
        self._http: httpx.AsyncClient | None = None
        self._json_queries = True
        self.directory = Directory(user_id=lambda old: keys.user_id(env, old))
        self._mfa_users = 0
        self.teams: list[dict[str, Any]] = []
        self.memberships: dict[str, list[dict[str, Any]]] = {}

    # ── plumbing ────────────────────────────────────────────────────────

    def http(self) -> httpx.AsyncClient:
        if self._http is None:
            self._http = httpx.AsyncClient(
                base_url=self.endpoint,
                headers={
                    "X-Appwrite-Project": self.project,
                    "X-Appwrite-Key": self.key,
                    "Content-Type": "application/json",
                },
                timeout=httpx.Timeout(60.0, connect=15.0),
                follow_redirects=True,
            )
        return self._http

    async def close(self) -> None:
        if self._http is not None:
            await self._http.aclose()

    async def get(self, path: str, params: Any = None) -> dict[str, Any]:
        try:
            response = await self.http().get(path, params=params)
        except httpx.HTTPError as exc:
            raise SourceError(f"Appwrite couldn't be reached at {self.endpoint}: {exc}") from exc
        if response.status_code == 401:
            raise SourceError(
                "Appwrite refused the API key (401): check the key and the project id"
            )
        if response.status_code >= 400:
            try:
                message = response.json().get("message", "")
            except ValueError:
                message = response.text[:200]
            raise SourceError(f"Appwrite answered {response.status_code} for {path}: {message}")
        return response.json()

    def _queries(self, limit: int, after: str | None) -> list[tuple[str, str]]:
        if self._json_queries:
            q = [("queries[]", json.dumps({"method": "limit", "values": [limit]}))]
            if after:
                q.append(("queries[]", json.dumps({"method": "cursorAfter", "values": [after]})))
            return q
        q = [("queries[]", f"limit({limit})")]
        if after:
            q.append(("queries[]", f'cursorAfter("{after}")'))
        return q

    async def pages(
        self, path: str, key: str, *alternatives: str
    ) -> AsyncIterator[list[dict[str, Any]]]:
        """Every item a list route returns, page by page. ``key`` (or one of *alternatives*) names the list in the answer."""
        after: str | None = None
        while True:
            try:
                answer = await self.get(path, self._queries(PAGE, after))
            except SourceError as exc:
                if self._json_queries and " 400 " in f" {exc} ":
                    # Servers before 1.5 take queries as strings: limit(100).
                    self._json_queries = False
                    answer = await self.get(path, self._queries(PAGE, after))
                else:
                    raise
            items = next(
                (answer[k] for k in (key, *alternatives) if isinstance(answer.get(k), list)), []
            )
            if not items:
                return
            yield items
            if len(items) < PAGE:
                return
            after = str(items[-1].get("$id"))

    async def total(self, path: str, key: str, *alternatives: str) -> int:
        answer = await self.get(path, self._queries(1, None))
        if isinstance(answer.get("total"), int):
            return int(answer["total"])
        return len(
            next((answer[k] for k in (key, *alternatives) if isinstance(answer.get(k), list)), [])
        )

    async def all(self, path: str, key: str, *alternatives: str) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        async for page in self.pages(path, key, *alternatives):
            out.extend(page)
        return out

    # ── reading the structure ───────────────────────────────────────────

    async def inspect(self) -> Snapshot:
        snapshot = Snapshot(source="appwrite", project=self.project)
        await self._read_teams(snapshot)
        await self._read_users_summary(snapshot)
        await self._read_databases(snapshot)
        await self._read_buckets(snapshot)
        snapshot.roles.update(self.directory.roles)
        snapshot.note(
            "manual",
            "auth",
            "auth settings",
            "Appwrite API keys can't read a project's auth settings (sign-up, providers, session length): set them "
            "in Auth settings",
        )
        snapshot.note(
            "manual",
            "other",
            "functions",
            "Appwrite Functions aren't moved: rebuild each as a flow (behind a route, on an event, or on a schedule)",
        )
        return snapshot

    async def _read_teams(self, snapshot: Snapshot) -> None:
        self.teams = await self.all("/teams", "teams")
        for team in self.teams:
            team_id = str(team.get("$id"))
            self.directory.teams[team_id] = str(team.get("name") or team_id)
            members = await self.all(f"/teams/{quote(team_id, safe='')}/memberships", "memberships")
            self.memberships[team_id] = members
            self.directory.team_role(team_id)
            for member in members:
                if member.get("$id") and member.get("userId"):
                    self.directory.memberships[str(member["$id"])] = str(member["userId"])
                for role in member.get("roles") or []:
                    self.directory.team_role(team_id, str(role))
        snapshot.organizations = len(self.teams)

    async def _read_users_summary(self, snapshot: Snapshot) -> None:
        snapshot.users = await self.total("/users", "users")
        # Labels are roles; knowing every one before the rules are made lets per-row permissions name them.
        async for page in self.pages("/users", "users"):
            for user in page:
                for label in user.get("labels") or []:
                    self.directory.label_role(str(label))
                if user.get("mfa"):
                    self._mfa_users += 1
        if self._mfa_users:
            snapshot.note(
                "manual",
                "users",
                "second factors",
                f"{self._mfa_users} people used two-step sign-in; Appwrite doesn't hand out their "
                "authenticator secrets, so they set it up again",
            )

    async def _read_databases(self, snapshot: Snapshot) -> None:
        databases = await self.all("/databases", "databases")
        taken: set[str] = set()
        for database in databases:
            db_id = str(database.get("$id"))
            collections = await self.all(
                f"/databases/{quote(db_id, safe='')}/collections", "collections", "tables"
            )
            for collection in collections:
                table = await self._collection(
                    snapshot, database, collection, taken, many=len(databases) > 1
                )
                snapshot.tables.append(table)
        # References between collections are known once every collection has a name.
        by_source = {t.source_name: t for t in snapshot.tables}
        for table in snapshot.tables:
            for column in table.columns:
                if column.holds == "ref":
                    target = by_source.get(column.ref_table)
                    if target is None:
                        column.holds = "plain"
                        continue
                    if column.shape == "id":
                        table.relations.append(
                            {
                                "name": _unique(column.name, {r["name"] for r in table.relations}),
                                "resource": target.name,
                                "field": column.name,
                                "type": "belongs_to",
                            }
                        )

    async def _collection(
        self,
        snapshot: Snapshot,
        database: dict[str, Any],
        collection: dict[str, Any],
        taken: set[str],
        *,
        many: bool,
    ) -> Table:
        db_id = str(database.get("$id"))
        col_id = str(collection.get("$id"))
        label = str(collection.get("name") or col_id)
        base = f"{database.get('name') or db_id}_{label}" if many else label
        name = names.resource_name(base, taken)
        table = Table(
            source_name=f"{db_id}/{col_id}",
            name=name,
            table=name,
            description=f"Moved from Appwrite: {database.get('name') or db_id} / {label}"[:500],
            primary_key="id",
            keys="remap",
            legacy_type="string",
            source_key=["$id"],
            created_column="$createdAt",
            updated_column="$updatedAt",
        )
        path = f"/databases/{quote(db_id, safe='')}/collections/{quote(col_id, safe='')}"
        attributes = collection.get("attributes")
        if attributes is None:
            attributes = collection.get("columns")
        if attributes is None:
            attributes = (await self.get(f"{path}/attributes")).get("attributes", [])
        indexes = collection.get("indexes")
        if indexes is None:
            indexes = (await self.get(f"{path}/indexes")).get("indexes", [])
        field_names: set[str] = set()
        for attribute in attributes:
            key = str(attribute.get("key") or "")
            if not key:
                continue
            status = str(attribute.get("status") or "available")
            if status != "available":
                snapshot.note(
                    "info",
                    "tables",
                    f"{table.source_name}.{key}",
                    f"was {status} in Appwrite: left out",
                )
                continue
            target = names.field_name(key)
            if target is None or target in names.RESERVED or target in field_names:
                target = names.safe_field_name(key, field_names)
                snapshot.note(
                    "info", "tables", f"{table.source_name}.{key}", f"renamed to {target}"
                )
            field_names.add(target)
            spec, lost = names.appwrite_field(target, attribute)
            if lost == "relationship":
                related = str(
                    attribute.get("relatedCollection") or attribute.get("relatedTable") or ""
                )
                relation = str(attribute.get("relationType") or "")
                side = str(attribute.get("side") or "parent")
                single = (
                    relation == "oneToOne"
                    or (relation == "manyToOne" and side == "parent")
                    or (relation == "oneToMany" and side == "child")
                )
                column = Column(
                    name=target,
                    source=key if target != key else "",
                    source_type=f"relationship {relation}",
                    field={"name": target, "type": "string"}
                    if single
                    else {"name": target, "type": "array", "items": {"type": "string"}},
                    holds="ref",
                    ref_table=f"{db_id}/{related}",
                    shape="id" if single else "ids",
                )
                table.columns.append(column)
                if not single:
                    snapshot.note(
                        "info",
                        "tables",
                        f"{table.source_name}.{key}",
                        "a to-many relationship is kept as a list of ids",
                    )
                continue
            if spec is None:
                continue
            if lost:
                snapshot.note("info", "tables", f"{table.source_name}.{key}", lost)
            column = Column(
                name=target,
                source=key if target != key else "",
                source_type=str(attribute.get("type")),
                field=spec,
                nullable=not attribute.get("required"),
            )
            if spec.get("type") == "string" and _USER_KEY.match(key):
                column.holds = "user"
                spec.pop("max_length", None)
                snapshot.note(
                    "info",
                    "tables",
                    f"{table.source_name}.{key}",
                    "read as a user id: values that are a moved person's id become their Pawabase id",
                )
            table.columns.append(column)
        if collection.get("documentSecurity") or collection.get("rowSecurity"):
            table.acl = True
            for acl in ("acl_read", "acl_update", "acl_delete"):
                table.columns.append(
                    Column(
                        name=acl,
                        source_type="$permissions",
                        field={
                            "name": acl,
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Who this row's own Appwrite permissions let in",
                        },
                    )
                )
        search: list[str] = []
        for index in indexes:
            kind = str(index.get("type") or "key")
            cols = [str(c) for c in (index.get("attributes") or index.get("columns") or [])]
            mapped = [next((c.name for c in table.columns if c.read_from == a), None) for a in cols]
            if not cols or not all(mapped):
                continue
            if kind == "fulltext":
                search.extend(m for m in mapped if m and m not in search)
                continue
            table.indexes.append(
                {
                    "name": re.sub(
                        r"[^A-Za-z0-9_]+", "_", str(index.get("key") or "_".join(mapped))
                    )[:55],
                    "columns": [{"name": m} for m in mapped],
                    "unique": kind == "unique",
                }
            )
        table.search = search[:10]
        table.rules = collection_rules(
            [str(p) for p in collection.get("$permissions") or []],
            self.directory,
            document_security=table.acl,
            enabled=collection.get("enabled", True) is not False,
        )
        for op, rule in table.rules.items():
            if not rule.exact:
                snapshot.note(
                    "review",
                    "rules",
                    f"{table.source_name} ({op})",
                    rule.note or "check this rule",
                    rule.source,
                )
        table.rows = await self.total(f"{path}/documents", "documents", "rows")
        return table

    async def _read_buckets(self, snapshot: Snapshot) -> None:
        taken: set[str] = set()
        for bucket in await self.all("/storage/buckets", "buckets"):
            bucket_id = str(bucket.get("$id"))
            accepts, unknown = [], []
            for ext in bucket.get("allowedFileExtensions") or []:
                mime = mimetypes.guess_type(f"x.{str(ext).lstrip('.')}")[0]
                if mime:
                    if mime not in accepts:
                        accepts.append(mime)
                else:
                    unknown.append(str(ext))
            if unknown:
                snapshot.note(
                    "review",
                    "storage",
                    f"bucket {bucket_id}",
                    f"file types {', '.join(unknown)} have no known content type: the bucket now accepts any file",
                )
                accepts = []
            rules, public = bucket_rules(
                [str(p) for p in bucket.get("$permissions") or []],
                self.directory,
                file_security=bool(bucket.get("fileSecurity")),
            )
            files_total = await self.total(
                f"/storage/buckets/{quote(bucket_id, safe='')}/files", "files"
            )
            item = Bucket(
                source_name=bucket_id,
                name=names.bucket_name(str(bucket.get("name") or bucket_id), taken),
                public=public,
                max_bytes=int(bucket.get("maximumFileSize") or 0),
                accepts=accepts,
                rules=rules,
                files=files_total,
            )
            for op, rule in rules.items():
                if not rule.exact:
                    snapshot.note(
                        "review", "storage", f"bucket {bucket_id} ({op})", rule.note, rule.source
                    )
            if bucket.get("enabled") is False:
                snapshot.note("info", "storage", f"bucket {bucket_id}", "was disabled in Appwrite")
            if bucket.get("encryption") or bucket.get("antivirus"):
                snapshot.note(
                    "info",
                    "storage",
                    f"bucket {bucket_id}",
                    "Appwrite's encryption and antivirus settings don't carry over; Pawabase storage encrypts at rest "
                    "where its object store does",
                )
            snapshot.buckets.append(item)

    # ── streams ─────────────────────────────────────────────────────────

    async def rows(self, table: Table) -> AsyncIterator[list[dict[str, Any]]]:
        db_id, col_id = table.source_name.split("/", 1)
        path = f"/databases/{quote(db_id, safe='')}/collections/{quote(col_id, safe='')}/documents"
        async for page in self.pages(path, "documents", "rows"):
            out = []
            for document in page:
                row = dict(document)
                row["__key__"] = str(document.get("$id"))
                if table.acl:
                    row.update(acl_lists(document.get("$permissions") or [], self.directory))
                out.append(row)
            yield out

    async def _ensure_teams(self) -> None:
        # The move opens a fresh source: teams read at planning time aren't here, and roles come from them.
        if not self.teams and not self.memberships:
            await self._read_teams(Snapshot(source="appwrite", project=self.project))

    async def users(self, snapshot: Snapshot) -> AsyncIterator[list[UserRecord]]:
        await self._ensure_teams()
        identities: dict[str, list[dict[str, Any]]] = {}
        try:
            for identity in await self.all("/users/identities", "identities"):
                user = str(identity.get("userId") or "")
                if user:
                    identities.setdefault(user, []).append(identity)
        except SourceError as exc:
            snapshot.note(
                "info",
                "users",
                "sign-in identities",
                f"couldn't be listed ({exc}): people sign in again with them",
            )
        unreadable = 0
        async for page in self.pages("/users", "users"):
            batch = []
            for user in page:
                record, note = self._user(user, identities)
                if note:
                    unreadable += 1
                batch.append(record)
            yield batch
        if unreadable:
            snapshot.note(
                "review",
                "users",
                "passwords",
                f"{unreadable} people had a password hash Pawabase can't check: they choose a new one with “Forgot password”",
            )

    def _user(
        self, user: dict[str, Any], identities: dict[str, list[dict[str, Any]]]
    ) -> tuple[UserRecord, str]:
        source_id = str(user.get("$id"))
        email = str(user.get("email") or "").strip().lower()
        if not email:
            email = f"{keys.user_id(self.env, source_id).lower()}@phone.invalid"
        password, note = passwords.from_appwrite(user)
        prefs = user.get("prefs")
        record = UserRecord(
            source_id=source_id,
            email=email,
            phone=str(user.get("phone") or "") or None,
            name=str(user.get("name") or "")[:200],
            password=password,
            email_verified_at=str(user.get("registration") or user.get("$createdAt") or "")
            if user.get("emailVerification")
            else None,
            created_at=str(user.get("registration") or user.get("$createdAt") or "") or None,
            last_login=str(user.get("accessedAt") or "") or None,
            disabled=user.get("status") is False,
            user_metadata=dict(prefs) if isinstance(prefs, dict) else {},
            app_metadata={"appwrite_id": source_id},
            roles=[self.directory.label_role(str(label)) for label in user.get("labels") or []],
        )
        for team_id, members in self.memberships.items():
            for member in members:
                if str(member.get("userId")) != source_id:
                    continue
                record.roles.append(self.directory.team_role(team_id))
                for role in member.get("roles") or []:
                    record.roles.append(self.directory.team_role(team_id, str(role)))
        record.roles = sorted(set(record.roles))
        for identity in identities.get(source_id, []):
            provider = str(identity.get("provider") or "")
            subject = str(identity.get("providerUid") or "")
            if provider and subject:
                record.identities.append(
                    {
                        "provider": provider,
                        "subject": subject,
                        "email": identity.get("providerEmail"),
                        "email_verified": False,
                    }
                )
        return record, note

    async def organizations(self) -> list[OrgRecord]:
        await self._ensure_teams()
        out = []
        taken: set[str] = set()
        for team in self.teams:
            team_id = str(team.get("$id"))
            slug = names.bucket_name(str(team.get("name") or team_id), taken)
            out.append(
                OrgRecord(
                    source_id=team_id,
                    name=str(team.get("name") or team_id)[:200],
                    slug=slug,
                    metadata={"appwrite_id": team_id, **(team.get("prefs") or {})},
                    members=[
                        {
                            "user_id": str(m.get("userId")),
                            "role": "owner" if "owner" in (m.get("roles") or []) else "member",
                        }
                        for m in self.memberships.get(team_id, [])
                        if m.get("userId") and m.get("confirm", True) is not False
                    ],
                )
            )
        return out

    async def files(
        self, bucket: Bucket, user_ids: dict[str, str]
    ) -> AsyncIterator[list[FileItem]]:
        async for page in self.pages(
            f"/storage/buckets/{quote(bucket.source_name, safe='')}/files", "files"
        ):
            items = []
            for f in page:
                file_id = str(f.get("$id"))
                file_name = (
                    re.sub(r"[/\\\x00-\x1f]+", "_", str(f.get("name") or file_id)) or file_id
                )
                items.append(
                    FileItem(
                        key=file_id,
                        target_key=f"{file_id}/{file_name}",
                        size=int(f.get("sizeOriginal") or f.get("sizeActual") or 0),
                        content_type=str(f.get("mimeType") or ""),
                        ref=file_id,
                    )
                )
            yield items

    async def download(self, bucket: Bucket, item: FileItem) -> AsyncIterator[bytes]:
        path = f"/storage/buckets/{quote(bucket.source_name, safe='')}/files/{quote(item.ref or item.key, safe='')}/download"
        async with self.http().stream("GET", path) as response:
            if response.status_code != 200:
                body = (await response.aread())[:200].decode(errors="replace")
                raise SourceError(
                    f"Appwrite answered {response.status_code} for file {item.key}: {body}"
                )
            async for chunk in response.aiter_bytes(1 << 20):
                yield chunk


def _unique(base: str, taken: set[str]) -> str:
    name = re.sub(r"_?ids?$", "", base) or base
    candidate, n = name, 2
    while candidate in taken:
        candidate = f"{name}_{n}"
        n += 1
    return candidate
