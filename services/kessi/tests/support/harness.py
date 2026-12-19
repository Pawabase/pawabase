"""The ``akz`` harness: kessi with two environments, a fake nesto, and the helpers the identity tests use.

The old tests set ``akz.api.auth`` (an environment's auth settings) and read ``akz.api.mail`` and ``akz.api.events``. Here the auth
settings are written through kessi's own ``PATCH /platform/v1/envs/{env}`` before every request, mail comes from kessi's outbox and
events from its in-memory bus. Both environments the old tests use, ``development`` (the default) and ``production``, exist.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from email.utils import parseaddr
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from sillo.testclient import AsyncTestClient
from tortoise.context import _current_context

from kessi.app import create_app
from kessi.container import Kessi
from kessi.control.environments.config import AuthConfig
from kessi.settings import Settings
from tests.support import compat

ADMIN = "harness-admin-token-0123456789"
ENVS = ("development", "production")


class AuthSettings(dict):
    """The old ``api.auth`` dict: every change is pushed to kessi before the next request."""

    def __init__(self) -> None:
        super().__init__()
        self.synced: dict[str, Any] = {}

    def pending(self) -> dict[str, Any] | None:
        if dict(self) == self.synced:
            return None
        change: dict[str, Any] = {key: None for key in self.synced if key not in self}
        change.update(dict(self))
        return change


class FakeNesto:
    """nesto as kessi calls it: the request log, the mail log, erasure and secrets, in memory."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.mails: list[dict[str, Any]] = []
        self.secrets: dict[str, str] = {}

    def mail(self, **row: Any) -> dict[str, Any]:
        row = {"id": f"m{len(self.mails) + 1}", **row}
        self.mails.append(row)
        return row

    def handle(self, request: httpx.Request) -> httpx.Response:
        env = request.headers.get("x-pawabase-env")
        path = request.url.path
        if path == "/mail/v1/send":
            return httpx.Response(201, json={"id": "m", "status": "logged"})
        if path == "/ops/v1/requests":
            user = request.url.params.get("user")
            since, before = request.url.params.get("since"), request.url.params.get("before")
            rows = [r for r in self.requests if r.get("env") == env and r.get("user") == user]
            rows = [r for r in rows if (not since or r["started_at"] >= since) and (not before or r["started_at"] < before)]
            rows.sort(key=lambda r: r["started_at"], reverse=True)
            limit = int(request.url.params.get("limit", "50"))
            return httpx.Response(200, json={"total": len(rows), "data": rows[:limit]})
        if path == "/ops/v1/privacy/erase":
            body = json.loads(request.content)
            erased = {"requests": 0, "emails": 0}
            for row in self.requests:
                if row.get("env") == env and row.get("user") == body["user_id"]:
                    row.update(user=None, ip=None, user_agent=None, country=None)
                    row["notes"] = {k: v for k, v in (row.get("notes") or {}).items() if k != "http"}
                    erased["requests"] += 1
            address = (body.get("email") or "").lower()
            for row in self.mails:
                recipients = [str(a) for a in row.get("to") or []]
                others = [a for a in recipients if parseaddr(a)[1].lower() != address]
                if address and len(others) != len(recipients):
                    row.update(to=others or ["erased"], html=None, text=None, data=None)
                    erased["emails"] += 1
            return httpx.Response(200, json=erased)
        if path.startswith("/env/v1/secrets/") and path.endswith("/value"):
            name = path.split("/")[4]
            if name in self.secrets:
                return httpx.Response(200, json={"value": self.secrets[name]})
            return httpx.Response(404, json={"detail": "no such secret"})
        return httpx.Response(404, json={"detail": f"fake nesto has no {path}"})


class FakePlatform:
    """What the old tests read: auth settings to set, the mail sent and the events published."""

    def __init__(self, kessi: Kessi) -> None:
        self.kessi = kessi
        self._auth = AuthSettings()

    @property
    def auth(self) -> AuthSettings:
        return self._auth

    @auth.setter
    def auth(self, value: dict[str, Any]) -> None:
        fresh = AuthSettings()
        fresh.update(value)
        fresh.synced = self._auth.synced
        self._auth = fresh

    @property
    def mail(self) -> list[dict[str, Any]]:
        return [{**m, "to": [m["to"]]} for m in self.kessi.mail.outbox]

    @property
    def events(self) -> list[dict[str, Any]]:
        return [{"env": e["env"], "name": e["type"], "payload": e["data"], "actor": e["actor"]} for e in self.kessi.events.memory]

    def last_link(self) -> str:
        return re.search(r"https?://\S+", self.mail[-1]["text"]).group(0)

    def last_token(self) -> str:
        return parse_qs(urlparse(self.last_link()).query)["token"][0]


class Http:
    """The old async test client: auth settings are pushed before each request."""

    def __init__(self, harness: Harness, client: AsyncTestClient) -> None:
        self.harness = harness
        self.client = client

    async def request(self, method: str, url: str, **kwargs: Any):
        await self.harness.sync()
        return await self.client.request(method, url, **kwargs)

    async def get(self, url: str, **kwargs: Any):
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, **kwargs: Any):
        return await self.request("POST", url, **kwargs)

    async def put(self, url: str, **kwargs: Any):
        return await self.request("PUT", url, **kwargs)

    async def patch(self, url: str, **kwargs: Any):
        return await self.request("PATCH", url, **kwargs)

    async def delete(self, url: str, **kwargs: Any):
        return await self.request("DELETE", url, **kwargs)

    async def aclose(self) -> None:
        await self.client.aclose()


class Admin:
    """The old ServiceClient: answers with the decoded body, raises :class:`compat.ServiceError` on an error status."""

    def __init__(self, harness: Harness) -> None:
        self.harness = harness

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        await self.harness.sync()
        headers = {"x-kessi-admin": ADMIN, **kwargs.pop("headers", {})}
        response = await self.harness.raw.request(method, path, headers=headers, **kwargs)
        try:
            body = response.json()
        except ValueError:
            body = response.text
        if response.status_code >= 400:
            raise compat.ServiceError(response.status_code, body, service="pawabase")
        return body

    async def get(self, path: str, **kwargs: Any) -> Any:
        return await self.request("GET", path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> Any:
        return await self.request("POST", path, **kwargs)

    async def put(self, path: str, **kwargs: Any) -> Any:
        return await self.request("PUT", path, **kwargs)

    async def patch(self, path: str, **kwargs: Any) -> Any:
        return await self.request("PATCH", path, **kwargs)

    async def delete(self, path: str, **kwargs: Any) -> Any:
        return await self.request("DELETE", path, **kwargs)


class Accounts:
    """``akz.accounts``: the old tests cleared its cache after changing settings."""

    def __init__(self, kessi: Kessi) -> None:
        self.kessi = kessi
        self.cache = self

    async def clear(self) -> None:
        self.kessi.configs.forget()

    async def delete(self, _key: str) -> None:
        self.kessi.configs.forget()

    @property
    def outbox(self) -> list[dict[str, Any]]:
        return self.kessi.mail.outbox


@dataclass
class HarnessSettings:
    """What the old tests read from settings."""

    jwt_master_secret: str = "unused: tokens are verified with the JWKS"
    internal_secret: str = "unused"
    lockout_threshold: int = 8
    public_url: str = compat.PUBLIC_URL


class Harness:
    def __init__(self, app: Any, raw: AsyncTestClient, kessi: Kessi, nesto: FakeNesto) -> None:
        self.nesto = nesto
        self.app = app
        self.raw = raw
        self.kessi = kessi
        self.api = FakePlatform(kessi)
        self.http = Http(self, raw)
        self.admin = Admin(self)
        self.accounts = Accounts(kessi)
        self.settings = HarnessSettings()
        self.pk = ""
        self.sk = ""

    def service_headers(self, env: str = "development") -> dict[str, str]:
        """What the old tests made with a service context token: a secret key."""
        return {"apikey": self.sk, "x-environment": env}

    async def sync(self) -> None:
        change = self.api.auth.pending()
        if change is None:
            return
        change = {key: value for key, value in change.items() if key in AuthConfig.WRITABLE}
        for env in ENVS:
            reply = await self.raw.patch(f"/platform/v1/envs/{env}", json={"auth": change}, headers={"x-kessi-admin": ADMIN})
            assert reply.status_code == 200, reply.text
        self.api.auth.synced = dict(self.api.auth)

    def headers(self, env: str = "development", token: str | None = None) -> dict[str, str]:
        headers = {"apikey": self.pk, "x-environment": env}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def signup(self, email: str = "ada@example.com", password: str = "correct-horse-1", **extra: Any) -> dict[str, Any]:
        response = await self.http.post("/auth/v1/signup", json={"email": email, "password": password, **extra}, headers=self.headers())
        assert response.status_code == 201, response.text
        return response.json()


@pytest.fixture
def harness_settings(database_url, monkeypatch) -> Settings:
    monkeypatch.setenv("SILLO_ENV_FILE", "")
    return Settings(
        database_url=database_url,
        generate_schemas=True,
        secret="harness-secret",
        admin_token=ADMIN,
        public_url=compat.PUBLIC_URL,
        hash_workers=2,
        mail_url="http://nesto.test",
        mail_key="nesto-key",
    )


@pytest.fixture
async def started(harness_settings):
    nesto = FakeNesto()
    transport = httpx.MockTransport(nesto.handle)
    kessi = Kessi(harness_settings, mail_transport=transport, http_transport=transport)
    app = create_app(harness_settings, kessi=kessi)
    await app._startup()
    raw = AsyncTestClient(app, base_url="http://accounts.test", follow_redirects=False)
    harness = Harness(app, raw, kessi, nesto)
    for env in ENVS:
        reply = await raw.post("/platform/v1/envs", json={"name": env, "project_name": "Acme"}, headers={"x-kessi-admin": ADMIN})
        assert reply.status_code == 201, reply.text
        made = reply.json()["keys"]
        if made.get("publishable"):
            harness.pk, harness.sk = made["publishable"], made["secret"]
    kessi.events.memory.clear()
    kessi.mail.outbox.clear()
    compat.JWKS.clear()
    compat.JWKS.update((await raw.get("/.well-known/jwks.json")).json())
    try:
        yield harness
    finally:
        await raw.aclose()
        await app._shutdown()


@pytest.fixture
def akz(started):
    """Enter the database context in the main thread, so the test's own task (and its direct model queries) inherits it."""
    token = _current_context.set(started.app.state["kessi.db"]._root_context)
    try:
        yield started
    finally:
        _current_context.reset(token)
