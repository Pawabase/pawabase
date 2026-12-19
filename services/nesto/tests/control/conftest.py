"""Control tests: nesto plus an in-memory fake of the other services."""

from __future__ import annotations

from typing import Any

import pytest
from sillo.testclient import AsyncTestClient
from tortoise.context import _current_context

from nesto.app import create_app
from nesto.control.services import owner
from tests.control.fake import FakeInstance, transport

NESTO_PREFIXES = (
    "/platform/v1/runtime",
    "/platform/v1/usage",
    "/platform/v1/code",
    "/docs/v1",
    "/studio",
    "/healthz",
    "/internal/v1/versions",
    "/internal/v1/code-files",
    "/internal/v1/imports",
    "/internal/v1/environments",
    "/openapi.json",
)
NESTO_ENV = ("previews", "promote", "versions", "code", "imports", "api-docs")


class ServiceError(Exception):
    def __init__(self, status: int, body: Any) -> None:
        super().__init__(f"answered {status}: {body}")
        self.status = status
        self.body = body


def env_in(path: str) -> str | None:
    parts = [p for p in path.split("?", 1)[0].split("/") if p]
    if "envs" in parts:
        index = parts.index("envs")
        if index + 1 < len(parts):
            return parts[index + 1]
    return None


def nesto_owns(path: str) -> bool:
    clean = path.split("?", 1)[0]
    if clean.startswith("/rest/"):
        return False
    if clean.startswith(NESTO_PREFIXES) or clean in ("/platform/v1/runtime", "/platform/v1/usage", "/platform/v1/code"):
        return True
    return owner(clean) == "nesto"


class Http:
    def __init__(self, client: AsyncTestClient, fake: FakeInstance, headers: dict[str, str]) -> None:
        self.client, self.fake, self.headers = client, fake, headers

    async def request(self, method: str, path: str, **kwargs: Any):
        extra = kwargs.pop("headers", {})
        headers = {**self.headers, **extra}
        named = env_in(path)
        if named and "x-environment" not in extra:
            headers["x-environment"] = named
        if nesto_owns(path) or path.startswith("/rest/"):
            if path.startswith("/rest/"):
                return await self._rest(method, path, headers, **kwargs)
            return await self.client.request(method, path, headers=headers, **kwargs)
        import httpx

        url = httpx.URL("http://fake.test" + path)
        content = kwargs.get("content")
        json_body = kwargs.get("json")
        req = httpx.Request(method, url, headers={**headers, "x-environment": headers.get("x-environment") or "development"}, json=json_body, content=content, params=kwargs.get("params"))
        return self.fake.handle(req)

    async def _rest(self, method: str, path: str, headers: dict[str, str], **kwargs: Any):
        import httpx

        parts = [p for p in path.split("/") if p]
        version = parts[1] if len(parts) > 1 else "v1"
        env = headers.get("x-environment") or "development"
        if version != "v1":
            reply = await self.client.get(
                f"/internal/v1/versions/{version}",
                params={"env": env},
                headers={**self.headers, "x-environment": env},
            )
            if reply.status_code == 404:
                return httpx.Response(404, json={"detail": "not found"})
            if reply.status_code >= 400:
                return httpx.Response(reply.status_code, json=reply.json() if reply.content else {"detail": reply.text})
            body = reply.json()
            if isinstance(body, dict) and body.get("status") == "retired":
                return httpx.Response(410, json={"detail": "retired"})
            # serve from the live tables, shaped by the version's resource fields
            resources = {r["name"]: r for r in (body.get("definitions") or {}).get("resources") or []}
            table = parts[2] if len(parts) > 2 else ""
            if table not in resources:
                return httpx.Response(404, json={"detail": "not found"})
            live = self.fake._table_rest(method, path.replace(f"/rest/{version}", "/rest/v1", 1), env, kwargs.get("json"))
            if live.status_code >= 400:
                return live
            if live.status_code == 200:
                payload = live.json()
                fields = {f["name"] for f in resources[table].get("fields") or []} | {"id", "created_at", "updated_at"}
                if isinstance(payload, dict) and "data" in payload:
                    payload["data"] = [{k: v for k, v in row.items() if k in fields} for row in payload["data"]]
                    return httpx.Response(200, json=payload)
            return live
        return self.fake._rest(method, path, env, kwargs.get("json"), headers)

    async def get(self, path: str, **kwargs: Any):
        return await self.request("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any):
        return await self.request("POST", path, **kwargs)

    async def put(self, path: str, **kwargs: Any):
        return await self.request("PUT", path, **kwargs)

    async def patch(self, path: str, **kwargs: Any):
        return await self.request("PATCH", path, **kwargs)

    async def delete(self, path: str, **kwargs: Any):
        return await self.request("DELETE", path, **kwargs)


class Studio:
    def __init__(self, http: Http) -> None:
        self.http = http

    async def call(self, method: str, path: str, **kwargs: Any) -> Any:
        response = await self.http.request(method, path, **kwargs)
        body = response.json() if response.content else None
        if response.status_code >= 400:
            raise ServiceError(response.status_code, body)
        return body

    async def get(self, path: str, **kwargs: Any) -> Any:
        return await self.call("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> Any:
        return await self.call("POST", path, **kwargs)

    async def put(self, path: str, **kwargs: Any) -> Any:
        return await self.call("PUT", path, **kwargs)

    async def patch(self, path: str, **kwargs: Any) -> Any:
        return await self.call("PATCH", path, **kwargs)

    async def delete(self, path: str, **kwargs: Any) -> Any:
        return await self.call("DELETE", path, **kwargs)

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        return await self.call(method, path, **kwargs)


class Api:
    def __init__(self, nesto: Any, kessi: Any, http: Http, fake: FakeInstance) -> None:
        self.nesto, self.kessi, self.http, self.fake = nesto, kessi, http, fake
        self.studio = Studio(http)

    def context_headers(self, env: str, role: str = "anon") -> dict[str, str]:
        return self.kessi.headers(secret=role == "service", env=env)

    def user_headers(self, env: str, user_id: str, roles: list[str] | None = None) -> dict[str, str]:
        return self.kessi.headers(user_id, env=env, roles=roles or [])

    async def drain(self, timeout: float = 60) -> None:
        for job in list(self.fake.jobs):
            await self.http.post("/internal/v1/imports/run", json={"kind": job.get("kind"), "payload": job.get("payload") or {}, "attempt": 1})
        self.fake.jobs.clear()


@pytest.fixture
def fake(kessi) -> FakeInstance:
    return FakeInstance(kessi=kessi)


@pytest.fixture
def outbound(fake):
    return transport(fake)


@pytest.fixture
def nesto(database_url, kessi, outbound, monkeypatch):
    import fakeredis.aioredis as fakeredis
    from gatekit.testing import SECRET

    from nesto.container import Nesto
    from nesto.settings import Settings

    monkeypatch.setenv("SILLO_ENV_FILE", "")
    redis = fakeredis.FakeRedis(decode_responses=True)
    settings = Settings(
        database_url=database_url,
        generate_schemas=True,
        secret="test-secret",
        public_url="http://nesto.test",
        run_workers=False,
        service_key=SECRET,
        studio_api_secret="studio-api-secret-for-the-tests-0123456789",
        kessi_url="http://kessi.test",
        tablo_url="http://tablo.test",
        binx_url="http://binx.test",
        pingr_url="http://pingr.test",
        hustl_url="http://hustl.test",
        mindr_url="http://mindr.test",
        tendo_url="http://tendo.test",
    )
    return Nesto(settings, kit=kessi.kit(redis=redis), redis=redis, transport=outbound)


SECRET = "studio-api-secret-for-the-tests-0123456789"
MINE, THEIRS = "01JPROJECTMINE0000000001", "01JPROJECTTHEIRS00000000002"
PASSWORD = "Sup3r-secret!pass"


def studio_token(project=MINE, *, audience="studio-api", ttl=300, secret=SECRET):
    import time

    import jwt

    claims = {
        "iss": "pawabase-cloud",
        "aud": audience,
        "sub": "ada@example.com",
        "exp": int(time.time()) + ttl,
    }
    if project:
        claims["project"] = project
    return jwt.encode(claims, secret, algorithm="HS256")


def studio_bearer(value=None):
    return {"Authorization": f"Bearer {value or studio_token()}"}


@pytest.fixture
async def api(nesto, kessi, fake):
    async with AsyncTestClient(create_app(nesto.settings, nesto=nesto)) as client:
        token = _current_context.set(nesto.db._root_context)
        try:
            http = Http(client, fake, kessi.headers(secret=True))
            yield Api(nesto, kessi, http, fake)
        finally:
            _current_context.reset(token)


@pytest.fixture
async def studio(nesto, kessi, fake):
    fake.envs["development"]["project_id"] = THEIRS
    for name, project, default in (
        ("main", MINE, True),
        ("mine-staging", MINE, False),
        ("staging", MINE, False),
        ("other-prod", THEIRS, False),
    ):
        fake.ensure(name)
        fake.envs[name]["project_id"] = project
        fake.envs[name]["is_default"] = default
    async with AsyncTestClient(create_app(nesto.settings, nesto=nesto)) as client:
        token = _current_context.set(nesto.db._root_context)
        try:
            yield client
        finally:
            _current_context.reset(token)
