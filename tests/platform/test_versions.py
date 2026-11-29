"""Promoting definitions between environments, and serving another environment's definitions as /rest/v2 over the same tables."""

import pytest

from pawabase_server.core.clients import ServiceError

ENVS = "/platform/v1/envs"
PUBLIC = {
    op: {"enabled": True, "policy": "public"}
    for op in ("list", "get", "create", "update", "delete")
}


def resource(name, *fields):
    return {
        "name": name,
        "fields": [{"name": n, "type": t, **extra} for n, t, extra in fields],
        "operations": PUBLIC,
    }


async def define(api, env, spec, *, migrate=True):
    """Create or replace a resource in *env*, with its table."""
    path = f"{ENVS}/{env}/resources"
    try:
        await api.studio.post(path, json=spec)
    except ServiceError as exc:
        assert exc.status == 409
        await api.studio.put(f"{path}/{spec['name']}", json=spec)
    if migrate:
        await api.studio.post(f"{path}/{spec['name']}/schema/apply", json={})


async def rest(api, env, version, path, method="get", **kwargs):
    return await getattr(api.http, method)(
        f"/rest/{version}{path}", headers=api.context_headers(env), **kwargs
    )


@pytest.fixture
async def two(api):
    await api.studio.post(ENVS, json={"name": "staging"})
    await define(api, "development", resource("posts", ("title", "string", {})))
    return api


async def test_promote_shows_what_will_change_before_changing_anything(two):
    api = two
    await define(api, "development", resource("widgets", ("label", "string", {})))

    review = await api.studio.post(
        f"{ENVS}/development/promote", json={"to": "staging", "dry_run": True}
    )

    assert review["dry_run"] is True and review["blocked"] == []
    assert sorted(review["definitions"]["resources"]["created"]) == ["posts", "widgets"]
    assert {t["resource"] for t in review["tables"]} == {"posts", "widgets"}
    assert (await api.studio.get(f"{ENVS}/staging/resources"))["data"] == []  # nothing was copied


async def test_promote_copies_definitions_and_creates_the_tables(two):
    api = two
    done = await api.studio.post(f"{ENVS}/development/promote", json={"to": "staging"})

    assert done["copied"]["resources"] == 1 and done["tables_changed"] == 1
    created = await rest(api, "staging", "v1", "/posts", "post", json={"title": "Dune"})
    assert created.status_code == 201, created.text
    assert (await rest(api, "staging", "v1", "/posts")).json()["data"][0]["title"] == "Dune"
    assert (await rest(api, "development", "v1", "/posts")).json()[
        "data"
    ] == []  # the data stayed in its own environment


async def test_promote_accepts_the_kind_names_studio_sends(two):
    api = two
    review = await api.studio.post(
        f"{ENVS}/development/promote",
        json={"to": "staging", "include": ["mail-templates"], "dry_run": True},
    )
    assert list(review["definitions"]) == ["mail_templates"]


async def test_promote_refuses_a_required_column_with_no_default_when_the_table_has_rows(two):
    api = two
    await api.studio.post(f"{ENVS}/development/promote", json={"to": "staging"})
    await rest(api, "staging", "v1", "/posts", "post", json={"title": "Dune"})
    await define(
        api,
        "development",
        resource("posts", ("title", "string", {}), ("isbn", "string", {"required": True})),
        migrate=False,
    )

    review = await api.studio.post(
        f"{ENVS}/development/promote", json={"to": "staging", "dry_run": True}
    )
    assert "already has rows" in review["blocked"][0]

    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{ENVS}/development/promote", json={"to": "staging"})
    assert refused.value.status == 409


async def test_a_version_is_served_next_to_v1_over_the_same_tables(two):
    api = two
    await rest(api, "development", "v1", "/posts", "post", json={"title": "Dune"})
    await define(
        api, "staging", resource("posts", ("title", "string", {}), ("subtitle", "string", {}))
    )
    await define(api, "staging", resource("widgets", ("label", "string", {})))

    check = await api.studio.post(
        f"{ENVS}/development/versions/check", json={"from_env": "staging"}
    )
    assert check["ok"] is True and check["difference"]["resources_added"] == ["widgets"]

    released = await api.studio.post(
        f"{ENVS}/development/versions",
        json={"from_env": "staging", "name": "v2", "notes": "adds widgets"},
    )
    assert released["name"] == "v2" and released["table_changes"] >= 1

    assert (await rest(api, "development", "v1", "/widgets")).status_code == 404  # v1 is untouched
    assert (await rest(api, "development", "v2", "/widgets")).status_code == 200
    old = (await rest(api, "development", "v1", "/posts")).json()["data"]
    new = (await rest(api, "development", "v2", "/posts")).json()["data"]
    assert old[0]["title"] == new[0]["title"] == "Dune"  # one set of rows
    assert "subtitle" in new[0] and "subtitle" not in old[0]  # the new column is only in v2's shape

    listed = (await api.studio.get(f"{ENVS}/development/versions"))["data"]
    assert [(v["name"], v["status"]) for v in listed] == [("v1", "live"), ("v2", "active")]


async def test_a_version_cannot_rename_or_retype_what_v1_uses(two):
    api = two
    await define(api, "staging", resource("posts", ("title", "integer", {})))

    check = await api.studio.post(
        f"{ENVS}/development/versions/check", json={"from_env": "staging"}
    )
    assert check["ok"] is False and "title" in check["problems"][0]

    with pytest.raises(ServiceError) as refused:
        await api.studio.post(
            f"{ENVS}/development/versions", json={"from_env": "staging", "name": "v2"}
        )
    assert refused.value.status == 409
    assert (await rest(api, "development", "v2", "/posts")).status_code == 404


async def test_a_version_can_leave_a_column_out_without_touching_it(two):
    api = two
    await define(
        api, "development", resource("posts", ("title", "string", {}), ("body", "string", {}))
    )
    await define(
        api, "staging", resource("posts", ("title", "string", {}), ("headline", "string", {}))
    )

    released = await api.studio.post(
        f"{ENVS}/development/versions", json={"from_env": "staging", "name": "v2"}
    )

    assert released["name"] == "v2"  # "headline" is added; "body" stays in the table for v1
    await rest(api, "development", "v1", "/posts", "post", json={"title": "Dune", "body": "text"})
    assert (await rest(api, "development", "v1", "/posts")).json()["data"][0]["body"] == "text"


async def test_names_are_checked_and_a_retired_version_stops_answering(two):
    api = two
    for bad in ("v1", "beta", "v0"):
        with pytest.raises(ServiceError) as refused:
            await api.studio.post(
                f"{ENVS}/development/versions", json={"from_env": "development", "name": bad}
            )
        assert refused.value.status == 422

    await api.studio.post(
        f"{ENVS}/development/versions", json={"from_env": "development", "name": "v2"}
    )
    with pytest.raises(ServiceError) as again:
        await api.studio.post(
            f"{ENVS}/development/versions", json={"from_env": "development", "name": "v2"}
        )
    assert again.value.status == 409

    assert (await rest(api, "development", "v2", "/posts")).status_code == 200
    await api.studio.post(f"{ENVS}/development/versions/v2/retire")
    assert (await rest(api, "development", "v2", "/posts")).status_code == 410
    assert (await rest(api, "development", "v1", "/posts")).status_code == 200


async def test_an_environment_made_for_a_project_is_filed_there_and_copies_only_from_it(api):
    from pawabase_server.core.context import STUDIO_PROJECT_HEADER
    from pawabase_server.core.ids import new_ulid
    from pawabase_server.db.models import Environment, Project

    mine = await Project.create(id=new_ulid(), slug="mine", name="Mine")
    other = await Project.create(id=new_ulid(), slug="other", name="Other")
    header = {STUDIO_PROJECT_HEADER: mine.id}

    made = await api.studio.request("POST", ENVS, json={"name": "mine-dev"}, headers=header)
    assert (await Environment.get(name=made["name"])).project_id == mine.id

    await api.studio.post(ENVS, json={"name": "plain"})  # no header: the default project, as before
    assert (await Environment.get(name="plain")).project_id != mine.id

    with pytest.raises(
        ServiceError
    ) as refused:  # "development" is in the default project, not this one
        await api.studio.request(
            "POST", ENVS, json={"name": "mine-copy", "copy_from": "development"}, headers=header
        )
    assert refused.value.status == 403
    assert other.id != mine.id


async def test_two_projects_can_each_have_an_environment_called_test(api):
    from pawabase_server.core.context import STUDIO_PROJECT_HEADER
    from pawabase_server.core.ids import new_ulid
    from pawabase_server.db.models import Environment, Project

    first = await Project.create(id=new_ulid(), slug="acme", name="Acme")
    second = await Project.create(id=new_ulid(), slug="globex", name="Globex")

    one = await api.studio.request(
        "POST", ENVS, json={"name": "test"}, headers={STUDIO_PROJECT_HEADER: first.id}
    )
    two_ = await api.studio.request(
        "POST", ENVS, json={"name": "test"}, headers={STUDIO_PROJECT_HEADER: second.id}
    )

    assert (one["name"], one["slug"]) == ("acme-test", "test")
    assert (two_["name"], two_["slug"]) == ("globex-test", "test")
    assert (await Environment.get(name="acme-test")).project_id == first.id

    with pytest.raises(ServiceError) as again:  # the same project cannot have two
        await api.studio.request(
            "POST", ENVS, json={"name": "test"}, headers={STUDIO_PROJECT_HEADER: first.id}
        )
    assert again.value.status == 409


async def test_a_new_environment_copied_from_another_comes_with_its_tables(two):
    api = two
    await define(api, "development", resource("widgets", ("label", "string", {})))

    made = await api.studio.post(ENVS, json={"name": "qa", "copy_from": "development"})

    assert made["copied"]["resources"] == 2 and made["copied"]["tables"]["created"] == 2
    assert made["copied"]["tables"]["failed"] == []
    # The tables exist and are empty: a copy brings the structure, not the other environment's rows.
    assert (await rest(api, "qa", "v1", "/widgets")).json()["data"] == []
    created = await rest(api, "qa", "v1", "/widgets", "post", json={"label": "first"})
    assert created.status_code == 201, created.text
    assert (await rest(api, "development", "v1", "/widgets")).json()["data"] == []
    report = await api.studio.get(f"{ENVS}/qa/resources/widgets/schema")
    assert report["state"] == "in_sync"
    history = await api.studio.get(f"{ENVS}/qa/schema/migrations")
    assert history["pending"] == []
    assert all(row["source"] == "initial" for row in history["data"])
    assert all(
        len(row["changes"]) == 1 and row["changes"][0]["op"] == "create_table"
        for row in history["data"]
    )


async def test_a_clone_keeps_source_deleted_tables_deleted(two):
    api = two
    await define(api, "development", resource("archived", ("label", "string", {})))
    await api.studio.post(
        f"{ENVS}/development/resources/archived/schema/drop", json={"confirm": "archived"}
    )
    source_report = await api.studio.get(f"{ENVS}/development/resources/archived/schema")
    assert source_report["state"] == "dropped"
    source_history = await api.studio.get(f"{ENVS}/development/schema/migrations")
    assert source_history["data"][0]["resource"] == "archived"

    made = await api.studio.post(ENVS, json={"name": "deleted-copy", "copy_from": "development"})

    assert (
        made["copied"]["tables"]["created"] == 1
    )  # the fixture's posts table; archived stays deleted
    with pytest.raises(ServiceError) as missing:
        await api.studio.get(f"{ENVS}/deleted-copy/resources/archived/schema")
    assert missing.value.status == 404
    history = await api.studio.get(f"{ENVS}/deleted-copy/schema/migrations")
    assert history["pending"] == []
    assert all(row["resource"] != "archived" for row in history["data"])


async def test_restoring_a_version_previews_the_change_then_backs_up_and_applies_it(two):
    from pawabase_server.db.models import BackupSnapshot, Resource

    api = two
    await define(api, "staging", resource("posts", ("title", "string", {})))
    await define(api, "staging", resource("widgets", ("label", "string", {})))
    await api.studio.post(
        f"{ENVS}/development/versions", json={"from_env": "staging", "name": "v2"}
    )
    # since then, development grew a table of its own and changed posts
    await define(api, "development", resource("comments", ("body", "string", {})))
    await define(
        api, "development", resource("posts", ("title", "string", {}), ("draft", "boolean", {}))
    )

    preview = await api.studio.get(f"{ENVS}/development/versions/v2/restore")
    assert preview["identical"] is False and preview["check"]["ok"] is True
    tables = next(c for c in preview["changes"] if c["kind"] == "resources")
    assert tables["added"] == ["widgets"] and tables["removed"] == ["comments"]
    assert [c["name"] for c in tables["changed"]] == ["posts"] and "fields" in tables["changed"][0][
        "fields"
    ]

    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{ENVS}/development/versions/v2/restore", json={"confirm": "v3"})
    assert refused.value.status == 422

    done = await api.studio.post(f"{ENVS}/development/versions/v2/restore", json={"confirm": "v2"})
    assert done["restored"] is True and done["backup"]
    environment = await (await api.platform.state("development")).environment.__class__.get(
        name="development"
    )
    names = sorted(await Resource.filter(environment=environment).values_list("name", flat=True))
    assert names == ["posts", "widgets"]
    backup = await BackupSnapshot.get(id=done["backup"])
    assert (
        backup.status == "complete"
        and backup.trigger == "before-restore"
        and backup.include == ["definitions"]
    )
    assert (
        await rest(api, "development", "v1", "/widgets")
    ).status_code == 200  # live now serves the restored definitions

    again = await api.studio.post(f"{ENVS}/development/versions/v2/restore", json={"confirm": "v2"})
    assert again["restored"] is False
    assert (await api.studio.get(f"{ENVS}/development/versions/v2/restore"))["identical"] is True
