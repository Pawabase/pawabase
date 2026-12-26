"""Moving an Appwrite project in, end to end, against a fake Appwrite that answers like its server API."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qsl, unquote, urlsplit

import httpx
import pytest

from control.control.importer import keys, runs
from control.control.importer.sources.appwrite import AppwriteSource
from control.platform.ids import is_ulid
from tests.control.hashes import bcrypt

PLATFORM = "/platform/v1"
ENDPOINT = "https://appwrite.test/v1"

USERS = [
    {
        "$id": "ada",
        "email": "ada@example.com",
        "name": "Ada",
        "password": bcrypt().hashpw(b"ada-pass-1", bcrypt().gensalt(rounds=4))
        .decode()
        .replace("$2b$", "$2y$"),
        "hash": "bcrypt",
        "hashOptions": {},
        "emailVerification": True,
        "status": True,
        "labels": ["admin"],
        "prefs": {"theme": "dark"},
        "registration": "2024-01-02T03:04:05.000+00:00",
        "mfa": False,
    },
    {
        "$id": "bob",
        "email": "bob@example.com",
        "name": "Bob",
        "password": hashlib.md5(b"bob-pass-1").hexdigest(),  # noqa: S324 - an old project's hash
        "hash": "md5",
        "hashOptions": {},
        "emailVerification": False,
        "status": True,
        "labels": [],
        "prefs": {},
        "registration": "2024-01-03T03:04:05.000+00:00",
        "mfa": True,
    },
]
TEAMS = [{"$id": "t1", "name": "Editors", "total": 1, "prefs": {}}]
MEMBERSHIPS = {
    "t1": [{"$id": "m1", "userId": "bob", "teamId": "t1", "roles": ["owner"], "confirm": True}]
}
COLLECTIONS = [
    {
        "$id": "notes",
        "name": "Notes",
        "enabled": True,
        "documentSecurity": True,
        "$permissions": [
            'read("users")',
            'create("users")',
            'update("team:t1")',
            'delete("label:admin")',
        ],
        "attributes": [
            {
                "key": "title",
                "type": "string",
                "status": "available",
                "required": True,
                "array": False,
                "size": 120,
            },
            {
                "key": "body",
                "type": "string",
                "status": "available",
                "required": False,
                "array": False,
                "size": 100000,
            },
            {
                "key": "userId",
                "type": "string",
                "status": "available",
                "required": False,
                "array": False,
                "size": 36,
            },
            {
                "key": "stars",
                "type": "integer",
                "status": "available",
                "required": False,
                "array": False,
                "min": 0,
                "max": 5,
            },
            {
                "key": "kind",
                "type": "string",
                "format": "enum",
                "elements": ["a", "b"],
                "status": "available",
                "required": False,
                "array": False,
                "size": 1,
            },
            {
                "key": "tags",
                "type": "string",
                "status": "available",
                "required": False,
                "array": True,
                "size": 20,
            },
            {
                "key": "folder",
                "type": "relationship",
                "status": "available",
                "relatedCollection": "folders",
                "relationType": "manyToOne",
                "side": "parent",
                "twoWay": False,
            },
        ],
        "indexes": [
            {"key": "by_user", "type": "key", "attributes": ["userId"], "orders": ["ASC"]},
            {"key": "search", "type": "fulltext", "attributes": ["title"], "orders": []},
        ],
    },
    {
        "$id": "folders",
        "name": "Folders",
        "enabled": True,
        "documentSecurity": False,
        "$permissions": ['read("any")'],
        "attributes": [
            {
                "key": "name",
                "type": "string",
                "status": "available",
                "required": True,
                "array": False,
                "size": 60,
            }
        ],
        "indexes": [],
    },
]
DOCUMENTS = {
    "folders": [
        {
            "$id": "f1",
            "name": "Inbox",
            "$createdAt": "2024-02-01T00:00:00.000+00:00",
            "$updatedAt": "2024-02-01T00:00:00.000+00:00",
            "$permissions": [],
        }
    ],
    "notes": [
        {
            "$id": "n1",
            "title": "Ada's note",
            "body": "hello",
            "userId": "ada",
            "stars": 4,
            "kind": "a",
            "tags": ["x"],
            "folder": {"$id": "f1", "name": "Inbox"},
            "$createdAt": "2024-02-02T00:00:00.000+00:00",
            "$updatedAt": "2024-02-03T00:00:00.000+00:00",
            "$permissions": ['read("user:ada")', 'update("user:ada")', 'delete("user:ada")'],
        },
        {
            "$id": "n2",
            "title": "Shared",
            "body": None,
            "userId": "someone-gone",
            "stars": None,
            "kind": None,
            "tags": [],
            "folder": None,
            "$createdAt": "2024-02-04T00:00:00.000+00:00",
            "$updatedAt": "2024-02-04T00:00:00.000+00:00",
            "$permissions": ['read("any")'],
        },
    ],
}
BUCKETS = [
    {
        "$id": "photos",
        "name": "Photos",
        "$permissions": ['read("any")', 'create("users")'],
        "fileSecurity": False,
        "enabled": True,
        "maximumFileSize": 5000000,
        "allowedFileExtensions": ["png", "jpg"],
    }
]
FILES = {"photos": [{"$id": "p1", "name": "cat.png", "mimeType": "image/png", "sizeOriginal": 4}]}


def _limit_and_after(request: httpx.Request) -> tuple[int, str | None]:
    limit, after = 25, None
    for _, raw in parse_qsl(urlsplit(str(request.url)).query):
        query = json.loads(raw)
        if query["method"] == "limit":
            limit = query["values"][0]
        if query["method"] == "cursorAfter":
            after = query["values"][0]
    return limit, after


def _page(items: list[dict], key: str, request: httpx.Request) -> httpx.Response:
    limit, after = _limit_and_after(request)
    start = next((i + 1 for i, item in enumerate(items) if item["$id"] == after), 0) if after else 0
    return httpx.Response(200, json={"total": len(items), key: items[start : start + limit]})


def handler(request: httpx.Request) -> httpx.Response:
    assert (
        request.headers["X-Appwrite-Project"] == "proj"
        and request.headers["X-Appwrite-Key"] == "key"
    )
    path = unquote(request.url.path).removeprefix("/v1")
    parts = path.strip("/").split("/")
    if path == "/teams":
        return _page(TEAMS, "teams", request)
    if parts[0] == "teams" and parts[-1] == "memberships":
        return _page(MEMBERSHIPS[parts[1]], "memberships", request)
    if path == "/users":
        return _page(USERS, "users", request)
    if path == "/users/identities":
        return _page(
            [
                {
                    "$id": "i1",
                    "userId": "bob",
                    "provider": "github",
                    "providerUid": "gh-9",
                    "providerEmail": "bob@example.com",
                }
            ],
            "identities",
            request,
        )
    if path == "/databases":
        return _page([{"$id": "main", "name": "Main"}], "databases", request)
    if path == "/databases/main/collections":
        return _page(COLLECTIONS, "collections", request)
    if parts[:3] == ["databases", "main", "collections"] and parts[-1] == "documents":
        return _page(DOCUMENTS[parts[3]], "documents", request)
    if path == "/storage/buckets":
        return _page(BUCKETS, "buckets", request)
    if parts[:2] == ["storage", "buckets"] and parts[-1] == "files":
        return _page(FILES[parts[2]], "files", request)
    if parts[:2] == ["storage", "buckets"] and parts[-1] == "download":
        return httpx.Response(200, content=b"\x89PNG")
    return httpx.Response(404, json={"message": f"no route {path}"})


@pytest.fixture
def fake_appwrite(monkeypatch):
    def http(self):
        if self._http is None:
            self._http = httpx.AsyncClient(
                base_url=self.endpoint,
                transport=httpx.MockTransport(handler),
                headers={"X-Appwrite-Project": self.project, "X-Appwrite-Key": self.key},
            )
        return self._http

    monkeypatch.setattr(AppwriteSource, "http", http)


async def test_moving_an_appwrite_project_in(api, fake_appwrite):
    run = await api.studio.post(
        f"{PLATFORM}/envs/development/imports",
        json={
            "source": "appwrite",
            "credentials": {"endpoint": ENDPOINT, "project_id": "proj", "api_key": "key"},
        },
    )
    assert run["state"] == "ready", run.get("error")
    assert (
        run["summary"]["tables"] == 2
        and run["summary"]["users"] == 2
        and run["summary"]["files"] == 1
    )
    assert set(run["roles"]) == {"admin", "team_editors", "team_editors_owner"}
    access = run["files"]["appwrite_access.pwa"]
    assert 'role("team_editors")' in access and 'role("admin")' in access
    assert "acl_read" in access
    assert any(f["subject"] == "second factors" for f in run["findings"])

    await api.studio.post(f"{PLATFORM}/envs/development/imports/{run['id']}/start", json={})
    await api.drain(timeout=60)
    done = await api.studio.get(f"{PLATFORM}/envs/development/imports/{run['id']}")
    assert done["state"] == "done", (done["error"], done["results"])

    ada_id, bob_id = keys.user_id("ada"), keys.user_id("bob")
    users = {
        u["email"]: u
        for u in (await api.studio.get(f"{PLATFORM}/envs/development/auth/users"))["data"]
    }
    assert users["ada@example.com"]["id"] == ada_id and "admin" in users["ada@example.com"]["roles"]
    assert {"team_editors", "team_editors_owner"} <= set(users["bob@example.com"]["roles"])

    # Both keep their passwords: bcrypt as it was, MD5 checked once and then replaced with Pawabase's own hash.
    for email, password in (("ada@example.com", "ada-pass-1"), ("bob@example.com", "bob-pass-1")):
        signed = await api.http.post(
            "/auth/v1/token",
            json={"email": email, "password": password},
            headers=api.context_headers("development"),
        )
        assert signed.status_code == 200, (email, signed.text)
    bob = api.fake.users["development"][bob_id]
    assert not str(bob.get("password") or "").startswith("pbimport$")

    notes = (await api.studio.get(f"{PLATFORM}/envs/development/resources/notes/records"))["data"]
    by_legacy = {n["legacy_id"]: n for n in notes}
    folders = (await api.studio.get(f"{PLATFORM}/envs/development/resources/folders/records"))[
        "data"
    ]
    assert is_ulid(by_legacy["n1"]["id"]) and by_legacy["n1"]["folder"] == folders[0]["id"]
    assert by_legacy["n1"]["userId"] == ada_id
    assert by_legacy["n2"]["userId"] == "someone-gone"  # not a moved person: left as it was
    assert by_legacy["n1"]["acl_read"] == [ada_id] and by_legacy["n2"]["acl_read"] == ["any"]

    # Per-document permissions still decide: Bob (signed in, not Ada) sees the shared note through "users", and only
    # Ada may change hers... Bob, as a team member, may update any note (update("team:t1")).
    as_bob = api.user_headers(user_id=bob_id, roles=["team_editors"])
    seen = (await api.http.get("/rest/v1/notes", headers=as_bob)).json()["data"]
    assert {n["title"] for n in seen} == {"Ada's note", "Shared"}

    objects = await api.studio.get(f"{PLATFORM}/envs/development/buckets/photos/objects?prefix=p1/")
    assert [o["key"] for o in objects["files"]] == ["p1/cat.png"]


async def test_a_move_cut_short_by_a_restart_can_be_started_again():
    old = datetime.now(UTC) - timedelta(minutes=10)
    silent = SimpleNamespace(state="running", error="", updated_at=old, save=AsyncMock())
    assert (await runs.settled(silent)).state == "failed" and "Start it again" in silent.error
    busy = SimpleNamespace(state="running", error="", updated_at=datetime.now(UTC), save=AsyncMock())
    assert (await runs.settled(busy)).state == "running"
