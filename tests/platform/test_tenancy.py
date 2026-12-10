"""A project's platform data in its own database: moved in, served from there, and moved back (db.tenancy, db.platform_move)."""

import pytest

from pawabase_server.db import platform_move, tenancy
from pawabase_server.db.models import AuthUser, Environment, EnvironmentIndex, KeyIndex, Project, ProjectPlatform
from pawabase_server.projects.manager import ProjectManager

PASSWORD = "Correct-horse-battery-9"


def sqlite_url(tmp_path, name):
    return f"sqlite://{tmp_path}/{name}/{{env}}.db"


async def make_shop(api, tmp_path):
    m = ProjectManager(api.settings, api.platform.box)
    await m.create_project(name="shop")
    await m.bind_database("shop", url=sqlite_url(tmp_path, "shop"))
    env = await m.create_environment("shop", "production")
    base = f"/platform/v1/envs/{env['key']}"
    await api.studio.post(f"{base}/resources", json={
        "name": "items", "fields": [{"name": "title", "type": "string"}],
        "operations": {"list": {"enabled": True, "policy": "public"}, "create": {"enabled": True, "policy": "public"}},
    })
    await api.studio.post(f"{base}/resources/items/schema/apply", json={})
    await api.studio.post(f"{base}/resources/items/records", json={"title": "before"})
    return env, base, (await Project.get(slug="shop")).id


async def signup(api, env, email):
    return await api.http.post("/auth/v1/signup", json={"email": email, "password": PASSWORD}, headers=api.context_headers(env))


async def test_the_registry_knows_every_environment_and_key(api, tmp_path):
    env, _, project_id = await make_shop(api, tmp_path)
    assert (await EnvironmentIndex.get(name=env["key"])).project_id == project_id
    assert await KeyIndex.filter(project_id=project_id).exists()


async def test_a_project_moved_into_its_own_database_is_served_from_there(api, tmp_path):
    env, base, project_id = await make_shop(api, tmp_path)
    first = await signup(api, env["key"], "ada@example.com")
    assert first.status_code in (200, 201), first.text

    moved = await platform_move.move_in(project_id)
    assert moved["moved"] and moved["rows"] > 0 and moved["tables"]["Environment"] == 1
    assert (await ProjectPlatform.get(project_id=project_id)).status == "ready"
    assert not await Environment.filter(name=env["key"]).exists()  # the installation's database no longer holds it
    assert not await AuthUser.filter(env=env["key"]).exists()
    assert (tmp_path / "shop" / "pawabase.db").exists()

    await api.studio.post(f"{base}/resources/items/records", json={"title": "after"})
    rows = (await api.studio.get(f"{base}/resources/items/records"))["data"]
    assert sorted(r["title"] for r in rows) == ["after", "before"]
    second = await signup(api, env["key"], "grace@example.com")
    assert second.status_code in (200, 201), second.text
    async with tenancy.use_project(project_id):
        assert await Environment.filter(name=env["key"]).exists()
        assert await AuthUser.filter(env=env["key"]).count() == 2
    assert not await AuthUser.filter(env=env["key"]).exists()

    back = await platform_move.move_out(project_id)
    assert back["moved"] and not await ProjectPlatform.exists(project_id=project_id)
    assert await AuthUser.filter(env=env["key"]).count() == 2
    rows = (await api.studio.get(f"{base}/resources/items/records"))["data"]
    assert sorted(r["title"] for r in rows) == ["after", "before"]


async def test_moving_twice_changes_nothing(api, tmp_path):
    _, _, project_id = await make_shop(api, tmp_path)
    await platform_move.move_in(project_id)
    again = await platform_move.move_in(project_id)
    assert again == {"moved": False, "already": True}


@pytest.mark.parametrize("moved_in", [False, True])
async def test_the_published_reference_opens_by_project_and_environment_name(api, tmp_path, moved_in):
    env, base, project_id = await make_shop(api, tmp_path)
    await api.studio.patch(base, json={"settings": {"public_docs": True}})
    if moved_in:
        await platform_move.move_in(project_id)
    for named in (env["key"], f"{project_id}.production", project_id):
        found = await api.http.get(f"/docs/v1/{named}/reference")
        assert found.status_code == 200, f"{named}: {found.text}"
        assert found.json()["document"]
