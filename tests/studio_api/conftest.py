import os
import time
from dataclasses import dataclass, field
from typing import Any

import pytest

os.environ.setdefault("SILLO_ENV_FILE", "")

PASSWORD = "Sup3r-secret!pass"
#: What the stand-in server signs the Explorer's application-user tokens with.
MASTER = "studio-test-jwt-master-secret-0123456789"


@dataclass
class FakeAkountz:
    """Signs an application user in with a real token, for the Explorer."""

    master: str
    calls: list[tuple[str, Any]] = field(default_factory=list)

    async def request(self, method: str, path: str, *, json: Any = None, **kwargs: Any) -> Any:
        from pawabase_server.core.clients import ServiceError
        from pawabase_server.core.tokens import issue_user_token

        self.calls.append((f"{method} {path}", json))
        self.last_kwargs = kwargs
        if path == "/auth/v1/token":
            if json.get("password") != PASSWORD:
                raise ServiceError(400, {"detail": "invalid email or password"}, service="akountz")
            token = issue_user_token(
                self.master,
                env=kwargs["context"].env,
                user_id="01ARZ3NDEKTSV4RRFFQ69G5FAV",
                jti="j1",
                session_id="s1",
                email=json["email"],
            )
            return {"access_token": token, "refresh_token": "r1", "token_type": "bearer"}
        if path.startswith("/admin/v1/"):
            return {"data": [{"id": "01ARZ3NDEKTSV4RRFFQ69G5FAV", "email": "u@example.com"}]}
        raise AssertionError(f"unexpected {method} {path}")

    async def post(self, path: str, **kwargs: Any) -> Any:
        return await self.request("POST", path, **kwargs)

    async def close(self) -> None:
        pass


ENVIRONMENTS = [
    {"name": "main", "is_default": True, "version": 3},
    {"name": "staging", "is_default": False, "version": 1},
]


@dataclass
class FakeApi:
    calls: list[tuple[str, str, Any, Any]] = field(default_factory=list)
    environments: list[dict[str, Any]] = field(
        default_factory=lambda: [dict(e) for e in ENVIRONMENTS]
    )

    async def request(
        self, method: str, path: str, *, json: Any = None, params: Any = None, **kwargs: Any
    ) -> Any:
        from pawabase_server.core.clients import ServiceError

        self.calls.append((method, path, json, params))
        self.last_kwargs = kwargs
        if path == "/platform/v1/runtime":
            return {"name": "Shop", "app_env": "testing", "environments": self.environments}
        if path == "/platform/v1/audit":
            return {"data": [{"actor": "studio", "action": "environment.created", "env": "main"}]}
        if path == "/platform/v1/blocks":
            return {"data": [{"name": "trigger.http"}]}
        if path == "/openapi.json":
            return {
                "openapi": "3.1.0",
                "info": {"title": "Pawabase runtime", "version": "1"},
                "paths": {
                    "/auth/v1/user": {
                        "get": {
                            "operationId": "auth.user",
                            "summary": "Signed-in user",
                            "responses": {"200": {"description": "User"}},
                        }
                    },
                    "/platform/v1/envs/{env}/events": {
                        "post": {
                            "operationId": "events.emit",
                            "tags": ["events"],
                            "summary": "Emit an event",
                            "parameters": [
                                {
                                    "name": "env",
                                    "in": "path",
                                    "required": True,
                                    "schema": {"type": "string"},
                                }
                            ],
                            "responses": {"202": {"description": "Accepted"}},
                        }
                    },
                    "/internal/v1/secrets": {
                        "get": {
                            "operationId": "internal.secrets",
                            "responses": {"200": {"description": "Internal"}},
                        }
                    },
                },
            }
        env = path.removeprefix("/platform/v1/envs/").split("/")[0]
        if path.startswith("/platform/v1/envs/") and env not in {
            e["name"] for e in self.environments
        }:
            raise ServiceError(404, {"detail": f"no environment {env!r}"}, service="api")
        if path == "/platform/v1/envs/main/overview":
            return {"resources": 2, "version": 3}
        if path == "/platform/v1/envs/main/openapi":
            return {"openapi": "3.1.0", "info": {"title": "Shop API"}, "paths": {}}
        if path == "/platform/v1/envs/main/schemas" and method == "POST":
            if not json.get("name"):
                raise ServiceError(422, {"detail": "name is required"}, service="api")
            return {"id": "01ARZ3NDEKTSV4RRFFQ69G5FAV", **json}
        return {"data": []}

    async def get(self, path: str, **kwargs: Any) -> Any:
        if path == "/v1/status":
            return {
                "ok": True,
                "services": {name: {"ok": True} for name in ("api", "auth", "realtime")},
            }
        return {"status": "ok"}

    async def close(self) -> None:
        pass

    async def request_raw(
        self,
        method: str,
        path: str,
        *,
        json: Any = None,
        params: Any = None,
        context: Any = None,
        headers: Any = None,
        content: bytes | None = None,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.raw_call = {
            "method": method,
            "path": path,
            "json": json,
            "params": params,
            "context": context,
            "headers": headers,
            "content": content,
        }
        if path.endswith(".zip"):
            return {
                "status": 200,
                "headers": {
                    "content-type": "application/zip",
                    "content-disposition": 'attachment; filename="main.zip"',
                    "set-cookie": "x=1",
                },
                "body": "PK\x03\x04",
                "content": b"PK\x03\x04\x14\x00\xff\xfe binary",
            }
        if path.startswith("/storage/v1/object/"):
            return {
                "status": 200,
                "headers": {"content-type": "image/png", "etag": '"abc"'},
                "body": None,
                "content": b"\x89PNG\r\n\x1a\n",
            }
        return {
            "status": 201,
            "headers": {"content-type": "application/json", "set-cookie": "secret=bad"},
            "body": {"id": 7, **(json or {})},
            "content": b'{"id": 7}',
        }


class FakeCore(FakeApi):
    """The server Studio manages: the management API, identity and realtime answer through the one client."""

    identity: Any = None

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        if path.startswith(("/auth/v1/", "/admin/v1/")):
            self.calls.append((method, path, kwargs.get("json"), kwargs.get("params")))
            self.last_kwargs = kwargs
            return await self.identity.request(method, path, **kwargs)
        return await super().request(method, path, **kwargs)

    async def post(self, path: str, **kwargs: Any) -> Any:
        return await self.request("POST", path, **kwargs)


def fake_core(settings: Any) -> FakeCore:
    core = FakeCore()
    core.identity = FakeAkountz(master=MASTER)
    return core


SECRET = "studio-api-secret-for-the-tests-0123456789"
MINE, THEIRS = "01JPROJECTMINE0000000001", "01JPROJECTTHEIRS00000000002"


def token(project=MINE, *, audience="studio-api", ttl=300, secret=SECRET):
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


def bearer(value=None):
    return {"Authorization": f"Bearer {value or token()}"}


async def gateway(scope, receive, send):
    """Stands in for the public gateway: everything that is not ``/studio`` reaches it."""
    await send({"type": "http.response.start", "status": 299, "headers": []})
    await send({"type": "http.response.body", "body": b"gateway"})


@dataclass
class Studio:
    """Studio in the browser, signed in for one project (``MINE``) of a runtime that also holds another's (``THEIRS``)."""

    http: Any
    #: One stand-in for the server; ``api``, ``accounts`` and ``angula`` are the same object.
    api: FakeCore
    accounts: FakeAkountz
    angula: FakeCore
    settings: Any


@pytest.fixture
async def studio():
    import httpx
    from sillo import SilloApp

    from pawabase_server.settings import Settings
    from pawabase_server.studio_api import StudioRouter, create_studio_api

    settings = Settings(_env_file=None, app_env="testing", studio_api_secret=SECRET)
    core = fake_core(settings)
    core.environments[:] = [
        {"name": "main", "is_default": True, "project_id": MINE},
        {"name": "staging", "is_default": False, "project_id": MINE},
        {"name": "other-prod", "is_default": False, "project_id": THEIRS},
    ]
    entry = StudioRouter(gateway, create_studio_api(SilloApp(), settings, client=core))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=entry), base_url="http://api.test", headers=bearer()
    ) as http:
        yield Studio(http=http, api=core, accounts=core.identity, angula=core, settings=settings)
