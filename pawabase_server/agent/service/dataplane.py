"""The Postgres server and the S3 server projects live on, reached with the administrator credentials this service holds.

A project gets one Postgres role (with a connection limit and a statement timeout), one database only that role can open and one bucket. The
role's password is derived from ``PAWABASE_AGENT_SECRET_SEED`` and the role's name, so creating a project is safe to repeat and nothing sensitive
is stored. Either half may be left unconfigured (no administrator URL, no S3 endpoint): that half is then skipped, which is how a development
machine with one SQLite file per project runs.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote, urlsplit

import asyncpg
import httpx

from pawabase_server.agent.service.errors import AgentError
from pawabase_server.settings import Settings

SAFE = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
BUCKET = re.compile(r"^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$")
CONNECTION_LIMIT = 12
STATEMENT_TIMEOUT = "60s"
EMPTY = hashlib.sha256(b"").hexdigest()
MAX_DELETE = 5000


def names_for(project_id: str) -> dict[str, str]:
    """The role, database and bucket of a project: the same for the same id, on every machine."""
    tag = re.sub(r"[^a-z0-9]", "", project_id.lower())[-12:] or "x"
    return {"role": f"p_{tag}", "database": f"p_{tag}_app", "bucket": f"pb-{tag}"}


def _check(role: str, database: str, bucket: str | None = None) -> None:
    if not (SAFE.match(role) and SAFE.match(database)) or (
        bucket is not None and not BUCKET.match(bucket)
    ):
        raise AgentError("could not derive safe data-plane names", status=500, code="names")


@dataclass(frozen=True)
class DataPlane:
    admin_url: str
    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    s3_region: str = "us-east-1"

    @classmethod
    def from_settings(cls, s: Settings) -> DataPlane:
        return cls(
            admin_url=s.agent_admin_database_url,
            s3_endpoint=(s.agent_s3_endpoint or s.storage_endpoint).rstrip("/"),
            s3_access_key=s.agent_s3_access_key or s.storage_access_key,
            s3_secret_key=s.agent_s3_secret_key or s.storage_secret_key,
            s3_region=s.agent_s3_region or s.storage_region or "us-east-1",
        )

    @property
    def has_database(self) -> bool:
        return bool(self.admin_url)

    @property
    def has_storage(self) -> bool:
        return bool(self.s3_endpoint and self.s3_access_key and self.s3_secret_key)

    # ── Postgres ─────────────────────────────────────────────────────────

    async def connect(self) -> Any:
        try:
            return await asyncpg.connect(self.admin_url, timeout=15, command_timeout=60)
        except (OSError, asyncpg.PostgresError, TimeoutError) as error:
            raise AgentError(
                f"the data plane's database is unreachable: {type(error).__name__}",
                status=502,
                code="database_unreachable",
            ) from error

    async def create_database(self, *, role: str, database: str, password: str) -> None:
        """Create (or re-assert) a role and the one database it owns, which no other role can open."""
        if not self.has_database:
            return
        _check(role, database)
        if not re.fullmatch(r"[0-9a-f]{16,128}", password):
            raise AgentError("a derived password is hexadecimal", status=500, code="names")
        connection = await self.connect()
        try:
            exists = await connection.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role)
            verb = "ALTER" if exists else "CREATE"
            # DDL takes no parameters: every name matched SAFE above and the password is hex.
            await connection.execute(
                f"{verb} ROLE {role} WITH LOGIN PASSWORD '{password}' CONNECTION LIMIT {CONNECTION_LIMIT}"
            )
            await connection.execute(
                f"ALTER ROLE {role} SET statement_timeout = '{STATEMENT_TIMEOUT}'"
            )
            if not await connection.fetchval(
                "SELECT 1 FROM pg_database WHERE datname = $1", database
            ):
                await connection.execute(f"CREATE DATABASE {database} OWNER {role}")
            await connection.execute(f"REVOKE ALL ON DATABASE {database} FROM PUBLIC")
        except asyncpg.PostgresError as error:
            raise AgentError(
                "the data plane could not create the project's database",
                status=502,
                code="database_failed",
                details=f"{type(error).__name__}: {error}"[:300],
            ) from error
        finally:
            await connection.close()
        # Best effort and idempotent, so a re-assert also upgrades a database made before vectors existed.
        await self.enable_vectors(database)

    async def enable_vectors(self, database: str) -> bool:
        """Turn on ``pgvector`` in a project's database. Only a superuser may (the extension is not trusted), which is why the agent does it.

        Returns whether the extension is there afterwards. A data plane whose Postgres was built without pgvector answers ``False``; vector
        fields then refuse with a message that says so, and nothing else is affected.
        """
        if not self.has_database:
            return False
        _check("x", database)
        try:
            connection = await asyncpg.connect(
                self.admin_url, database=database, timeout=15, command_timeout=60
            )
        except (OSError, asyncpg.PostgresError, TimeoutError):
            return False
        try:
            await connection.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
            return True
        except asyncpg.PostgresError:
            return False
        finally:
            await connection.close()

    async def drop_database(self, *, role: str, database: str) -> None:
        if not self.has_database:
            return
        _check(role, database)
        connection = await self.connect()
        try:
            await connection.execute(f"DROP DATABASE IF EXISTS {database} WITH (FORCE)")
            await connection.execute(f"DROP ROLE IF EXISTS {role}")
        except asyncpg.PostgresError as error:
            raise AgentError(
                "the data plane could not remove the project's database",
                status=502,
                code="database_failed",
                details=f"{type(error).__name__}: {error}"[:300],
            ) from error
        finally:
            await connection.close()

    async def database_sizes(self, databases: list[str]) -> dict[str, int]:
        """Bytes used by each named database (those that exist), in one query."""
        if not self.has_database or not databases:
            return {}
        connection = await self.connect()
        try:
            rows = await connection.fetch(
                "SELECT datname, pg_database_size(datname) AS size FROM pg_database WHERE datname = ANY($1::text[])",
                databases,
            )
            return {row["datname"]: int(row["size"]) for row in rows}
        finally:
            await connection.close()

    async def server_stats(self) -> dict[str, Any]:
        """Connections and size of the Postgres server as a whole."""
        if not self.has_database:
            return {"configured": False}
        connection = await self.connect()
        try:
            row = await connection.fetchrow(
                "SELECT (SELECT count(*) FROM pg_stat_activity) AS connections,"
                " (SELECT setting::int FROM pg_settings WHERE name = 'max_connections') AS max_connections,"
                " (SELECT sum(pg_database_size(datname)) FROM pg_database) AS bytes,"
                " (SELECT count(*) FROM pg_database WHERE datname LIKE 'p\\_%\\_app') AS project_databases"
            )
            return {
                "configured": True,
                "connections": int(row["connections"]),
                "max_connections": int(row["max_connections"]),
                "bytes": int(row["bytes"] or 0),
                "project_databases": int(row["project_databases"]),
            }
        finally:
            await connection.close()

    # ── S3 ───────────────────────────────────────────────────────────────

    def _sign(self, method: str, path: str, query: str) -> dict[str, str]:
        """AWS Signature Version 4 headers for a request with an empty body, path-style addressing."""
        moment = dt.datetime.now(dt.UTC)
        stamp, day = moment.strftime("%Y%m%dT%H%M%SZ"), moment.strftime("%Y%m%d")
        headers = {
            "host": urlsplit(self.s3_endpoint).netloc,
            "x-amz-content-sha256": EMPTY,
            "x-amz-date": stamp,
        }
        names = ";".join(sorted(headers))
        canonical = "\n".join(
            [
                method,
                quote(path, safe="/-_.~"),
                query,
                "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)),
                names,
                EMPTY,
            ]
        )
        scope = f"{day}/{self.s3_region}/s3/aws4_request"
        to_sign = "\n".join(
            ["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode()).hexdigest()]
        )

        def mac(key: bytes, message: str) -> bytes:
            return hmac.new(key, message.encode(), hashlib.sha256).digest()

        key = mac(
            mac(mac(mac(f"AWS4{self.s3_secret_key}".encode(), day), self.s3_region), "s3"),
            "aws4_request",
        )
        signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
        return {
            "x-amz-content-sha256": EMPTY,
            "x-amz-date": stamp,
            "authorization": (
                f"AWS4-HMAC-SHA256 Credential={self.s3_access_key}/{scope}, "
                f"SignedHeaders={names}, Signature={signature}"
            ),
        }

    async def s3(
        self, method: str, path: str, query: dict[str, str] | None = None
    ) -> tuple[int, str]:
        query = query or {}
        canonical = "&".join(
            f"{quote(k, safe='-_.~')}={quote(v, safe='-_.~')}" for k, v in sorted(query.items())
        )
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
                answer = await client.request(
                    method,
                    f"{self.s3_endpoint}{path}",
                    headers=self._sign(method, path, canonical),
                    params=query or None,
                )
        except httpx.HTTPError as error:
            raise AgentError(
                f"the data plane's storage is unreachable: {type(error).__name__}",
                status=502,
                code="storage_unreachable",
            ) from error
        return answer.status_code, answer.text

    @staticmethod
    def _fail(action: str, status: int, body: str) -> AgentError:
        return AgentError(
            f"the data plane could not {action}",
            status=502,
            code="storage_failed",
            details={"status": status, "body": body[:300]},
        )

    async def create_bucket(self, bucket: str) -> None:
        if not self.has_storage:
            return
        _check("r", "d", bucket)
        status, body = await self.s3("PUT", f"/{bucket}")
        if status >= 300 and not (status == 409 and "BucketAlreadyOwnedByYou" in body):
            raise self._fail("create the project's bucket", status, body)

    async def drop_bucket(self, bucket: str) -> None:
        """Empty and remove a bucket. Its objects are gone for good."""
        if not self.has_storage:
            return
        _check("r", "d", bucket)
        removed = 0
        while True:
            status, body = await self.s3("GET", f"/{bucket}", {"list-type": "2"})
            if status == 404:
                return
            if status >= 300:
                raise self._fail("list the project's bucket", status, body)
            keys = re.findall(r"<Key>([^<]+)</Key>", body)
            if not keys:
                break
            for key in keys:
                code, answer = await self.s3("DELETE", f"/{bucket}/{key}")
                if code >= 300 and code != 404:
                    raise self._fail("remove an object of the project's bucket", code, answer)
            removed += len(keys)
            if removed > MAX_DELETE:
                raise AgentError(
                    "this bucket is too large to remove in one step",
                    status=502,
                    code="storage_failed",
                )
        status, body = await self.s3("DELETE", f"/{bucket}")
        if status >= 300 and status != 404:
            raise self._fail("remove the project's bucket", status, body)

    async def check(self) -> dict[str, Any]:
        """Whether each half can be reached with the credentials held, without changing anything."""
        report: dict[str, Any] = {}
        if self.has_database:
            try:
                connection = await self.connect()
                try:
                    await connection.fetchval("SELECT 1")
                    vectors = bool(
                        await connection.fetchval(
                            "SELECT 1 FROM pg_available_extensions WHERE name = 'vector'"
                        )
                    )
                finally:
                    await connection.close()
                report["database"] = {"configured": True, "ok": True, "vectors": vectors}
            except AgentError as error:
                report["database"] = {"configured": True, "ok": False, "error": error.message}
        else:
            report["database"] = {"configured": False, "ok": True}
        if self.has_storage:
            try:
                status, _ = await self.s3("GET", "/")
                report["storage"] = {"configured": True, "ok": status < 300, "status": status}
            except AgentError as error:
                report["storage"] = {"configured": True, "ok": False, "error": error.message}
        else:
            report["storage"] = {"configured": False, "ok": True}
        report["ok"] = report["database"]["ok"] and report["storage"]["ok"]
        return report
