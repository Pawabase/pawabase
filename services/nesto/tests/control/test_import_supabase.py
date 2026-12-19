"""Moving a Supabase project in, end to end, against a real Postgres shaped like one.

Needs a Postgres it may create databases on: ``NESTO_TEST_POSTGRES`` (such as
``postgres://postgres:test@127.0.0.1:55432/postgres``). Skipped without it.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import asyncpg
import pytest

from nesto.control.importer import keys
from nesto.control.importer.sources.supabase import SupabaseSource
from nesto.platform.ids import is_ulid
from tests.conftest import ADMIN_URL as NESTO_ADMIN
from tests.control.hashes import bcrypt

ADMIN_URL = os.environ.get("NESTO_TEST_POSTGRES") or NESTO_ADMIN or ""
pytestmark = pytest.mark.skipif(not ADMIN_URL, reason="no Postgres for the Supabase fixture")

PLATFORM = "/platform/v1"
ADA = "11111111-1111-4111-8111-111111111111"
BOB = "22222222-2222-4222-8222-222222222222"
GHOST = "33333333-3333-4333-8333-333333333333"
TOTP = "JBSWY3DPEHPK3PXP"


@pytest.fixture
async def supabase():
    """A fresh database loaded with the fixture and some people, posts and files."""
    name = f"supa_{uuid.uuid4().hex[:10]}"
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{name}"')
    await admin.close()
    url = ADMIN_URL.rsplit("/", 1)[0] + f"/{name}"
    db = await asyncpg.connect(url)
    try:
        await db.execute((Path(__file__).parent / "supabase_fixture.sql").read_text())
    except asyncpg.DuplicateObjectError:
        # Roles are cluster-wide: a second database on the same server already has them.
        sql = (Path(__file__).parent / "supabase_fixture.sql").read_text()
        await db.execute(
            "\n".join(line for line in sql.splitlines() if not line.startswith("CREATE ROLE"))
        )
    hashed = (
        bcrypt().hashpw(b"ada-password-1", bcrypt().gensalt(rounds=4)).decode().replace("$2b$", "$2a$")
    )
    await db.execute(
        """INSERT INTO auth.users (id, email, encrypted_password, email_confirmed_at, raw_user_meta_data, raw_app_meta_data)
           VALUES ($1, 'ada@example.com', $2, now(), '{"full_name": "Ada Lovelace"}', '{"provider": "email", "role": "admin"}'),
                  ($3, 'bob@example.com', '', NULL, '{}', '{"provider": "google"}'),
                  ($4, 'ghost@example.com', '', NULL, '{}', '{}')""",
        uuid.UUID(ADA),
        hashed,
        uuid.UUID(BOB),
        uuid.UUID(GHOST),
    )
    await db.execute("UPDATE auth.users SET deleted_at = now() WHERE id = $1", uuid.UUID(GHOST))
    await db.execute(
        "INSERT INTO auth.identities (provider_id, user_id, identity_data, provider) VALUES ('g-123', $1, '{\"email\": \"bob@example.com\"}', 'google')",
        uuid.UUID(BOB),
    )
    await db.execute(
        "INSERT INTO auth.mfa_factors (user_id, friendly_name, factor_type, status, secret) VALUES ($1, 'Phone', 'totp', 'verified', $2)",
        uuid.UUID(ADA),
        TOTP,
    )
    await db.execute(
        "INSERT INTO public.profiles (id, username) VALUES ($1, 'ada'), ($2, 'bob')",
        uuid.UUID(ADA),
        uuid.UUID(BOB),
    )
    await db.execute(
        """INSERT INTO public.posts (id, user_id, title, body, published, tags, mood, meta) VALUES
           (1, $1, 'Ada public', 'x', true, ARRAY['a','b'], 'live', '{"n": 1}'),
           (2, $1, 'Ada draft', 'y', false, NULL, 'draft', NULL),
           (3, $2, 'Bob draft', 'z', false, NULL, 'draft', NULL)""",
        uuid.UUID(ADA),
        uuid.UUID(BOB),
    )
    await db.execute(
        "INSERT INTO public.comments (post_id, author_id, body) VALUES (1, $1, 'Nice')",
        uuid.UUID(BOB),
    )
    await db.execute("INSERT INTO public.settings VALUES ('theme', 'dark')")
    await db.execute(
        "INSERT INTO storage.buckets (id, name, public, allowed_mime_types) VALUES ('avatars', 'avatars', false, ARRAY['image/png']), ('public-assets', 'public-assets', true, NULL)"
    )
    await db.execute(
        'INSERT INTO storage.objects (bucket_id, name, metadata) VALUES (\'avatars\', $1, \'{"mimetype": "image/png", "size": 4}\')',
        f"{ADA}/me.png",
    )
    await db.close()
    try:
        yield url
    finally:
        admin = await asyncpg.connect(ADMIN_URL)
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


async def _plan(api, url: str) -> dict:
    return await api.studio.post(
        f"{PLATFORM}/envs/development/imports",
        json={
            "source": "supabase",
            "credentials": {
                "database_url": url,
                "project_url": "https://abcdefghijklmnopqrst.supabase.co",
                "service_role_key": "service-key",
            },
        },
    )


async def test_planning_reads_everything_and_changes_nothing(api, supabase):
    run = await _plan(api, supabase)
    assert run["state"] == "ready", run.get("error")
    summary = run["summary"]
    assert summary["tables"] == 4 and summary["users"] == 2 and summary["buckets"] == 2
    tables = {t["source"]: t for t in run["tables"]}
    assert (
        tables["public.posts"]["keys"] == "remap"
        and tables["public.posts"]["owner_field"] == "user_id"
    )
    assert tables["public.comments"]["keys"] == "keep"
    assert run["roles"] == {"admin": "Was a role claim in Supabase (app_metadata.role)"}
    # The policy that calls the project's own function is the one rule left for a person.
    review = [f for f in run["findings"] if f["level"] == "review" and f["area"] == "rules"]
    assert any("is_editor" in f["message"].lower() for f in review), review
    manual = {f["subject"] for f in run["findings"] if f["level"] == "manual"}
    assert {"public.live_posts", "public.touch()", "public.posts trigger posts_touch"} <= manual
    assert any("row level security was off" in f["message"] for f in run["findings"])
    access = run["files"]["supabase_access.pwa"]
    assert 'owner("user_id") or record.published == true' in access
    assert 'role("admin") or owner("user_id")' in access
    assert "REVIEW" in access
    assert run["plan"]["ok"] and not any(c["destructive"] for c in run["plan"]["changes"])
    # Nothing was made yet.
    resources = await api.studio.get(f"{PLATFORM}/envs/development/resources")
    assert "posts" not in {r["name"] for r in resources["data"]}


async def test_moving_in_copies_people_rows_and_files(api, supabase, monkeypatch):
    async def fake_download(self, bucket, item):
        yield b"\x89PNG"

    monkeypatch.setattr(SupabaseSource, "download", fake_download)
    run = await _plan(api, supabase)
    started = await api.studio.post(
        f"{PLATFORM}/envs/development/imports/{run['id']}/start", json={}
    )
    assert started["state"] == "queued"
    await api.drain(timeout=60)
    done = await api.studio.get(f"{PLATFORM}/envs/development/imports/{run['id']}")
    assert done["state"] == "done", (done["error"], done["results"])
    assert done["backup_snapshot_id"]
    assert done["can_resume"] is False  # the source's keys are gone

    ada_id = keys.user_id("development", ADA)
    bob_id = keys.user_id("development", BOB)
    users = await api.studio.get(f"{PLATFORM}/envs/development/auth/users")
    by_email = {u["email"]: u for u in users["data"]}
    assert (
        set(by_email) >= {"ada@example.com", "bob@example.com"}
        and "ghost@example.com" not in by_email
    )
    assert by_email["ada@example.com"]["id"] == ada_id
    assert "admin" in by_email["ada@example.com"]["roles"]

    # Ada signs in with her Supabase password, and has her second factor.
    signed_in = await api.http.post(
        "/auth/v1/token",
        json={"email": "ada@example.com", "password": "ada-password-1"},
        headers=api.context_headers("development"),
    )
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json().get("mfa_required") or signed_in.json().get("challenge"), (
        signed_in.json()
    )

    # Rows: new keys, old ones kept, owners pointing at the moved people.
    posts = (await api.studio.get(f"{PLATFORM}/envs/development/resources/posts/records?limit=10"))[
        "data"
    ]
    assert len(posts) == 3 and all(is_ulid(p["id"]) for p in posts)
    by_legacy = {p["legacy_id"]: p for p in posts}
    assert by_legacy[1]["user_id"] == ada_id and by_legacy[3]["user_id"] == bob_id
    assert by_legacy[1]["tags"] == ["a", "b"] and by_legacy[1]["meta"] == {"n": 1}
    comments = (await api.studio.get(f"{PLATFORM}/envs/development/resources/comments/records"))[
        "data"
    ]
    assert comments[0]["post_id"] == by_legacy[1]["id"] and comments[0]["author_id"] == bob_id
    profiles = (await api.studio.get(f"{PLATFORM}/envs/development/resources/profiles/records"))[
        "data"
    ]
    assert {p["id"] for p in profiles} == {ada_id, bob_id}

    # The rules hold: Bob sees published posts and his own, not Ada's draft.
    bob = api.user_headers("development", user_id=bob_id)
    seen = (await api.http.get("/rest/v1/posts", headers=bob)).json()["data"]
    assert {p["title"] for p in seen} == {"Ada public", "Bob draft"}

    # Ada's avatar moved into a folder named with her new id.
    objects = await api.studio.get(f"{PLATFORM}/envs/development/buckets/avatars/objects")
    keys_seen = [o["key"] for o in objects["files"]]
    assert f"{ada_id}/me.png" in keys_seen, objects

    # Moving in again (to catch up) updates what the first move made instead of adding a second copy.
    again = await _plan(api, supabase)
    assert again["state"] == "ready", again.get("error")
    assert again["files"].keys() == done["files"].keys()
    assert not [
        c for c in again["plan"]["changes"] if c["action"] == "create" and c["kind"] == "resource"
    ]
    await api.studio.post(f"{PLATFORM}/envs/development/imports/{again['id']}/start", json={})
    await api.drain(timeout=60)
    second = await api.studio.get(f"{PLATFORM}/envs/development/imports/{again['id']}")
    assert second["state"] == "done", (second["error"], second["results"])
    posts = (await api.studio.get(f"{PLATFORM}/envs/development/resources/posts/records?limit=10"))[
        "data"
    ]
    assert len(posts) == 3
    resources = await api.studio.get(f"{PLATFORM}/envs/development/resources")
    assert not [r for r in resources["data"] if r["name"].endswith("_moved")]
