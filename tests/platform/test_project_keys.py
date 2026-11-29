"""API keys belong to a project and reach all of its environments, or only some.

A client names its project and, optionally, the environment it means by its name in the project; naming none reaches the project's
default environment. Keys made before keys belonged to projects are limited to their one environment, so they behave as they always did.
"""

import pytest

from pawabase_server.core.context import CONTEXT_HEADER, PlatformContext
from pawabase_server.core.tokens import issue_context_token
from pawabase_server.db.models import ApiKey, Environment
from pawabase_server.edge.key_resolver import KeyRejected, lookup_key
from pawabase_server.edge.pipeline import project_alias
from pawabase_server.environments import keys

ALL = "/platform/v1"
DEV = f"{ALL}/envs/development"


@pytest.fixture
async def project(api):
    """The default project with three environments: development (its default), staging and production."""
    names = {e["name"] for e in (await api.studio.get(f"{ALL}/envs"))["data"]}
    for name in ("staging", "production"):
        if name not in names:
            await api.studio.post(f"{ALL}/envs", json={"name": name})
    return api


async def make(api, body):
    return await api.studio.post(f"{DEV}/keys", json={"name": "k", "role": "secret", **body})


async def project_id():
    return (await Environment.get(name="development")).project_id


async def test_the_project_gets_one_pair_of_keys_and_its_first_environment_is_the_default(project):
    dev = await Environment.get(name="development")
    assert dev.is_default
    assert not (await Environment.get(name="staging")).is_default
    pairs = await ApiKey.filter(project_id=dev.project_id, environments=[]).values_list(
        "role", flat=True
    )
    # Creating staging and production made no new keys: the project's keys reach them.
    assert sorted(pairs).count("secret") <= 1 and sorted(pairs).count("publishable") <= 1


async def test_a_key_made_without_naming_environments_reaches_only_its_own_as_before(project):
    made = await make(project, {})
    assert made["environments"] == ["development"] and made["project_id"] == await project_id()
    assert (await lookup_key(made["key"]))["env"] == "development"
    assert (await lookup_key(made["key"], "development"))["env"] == "development"
    with pytest.raises(KeyRejected, match="does not reach environment 'production'"):
        await lookup_key(made["key"], "production")


async def test_a_whole_project_key_reaches_every_environment_and_defaults_to_the_projects_default(
    project,
):
    made = await make(project, {"environments": "all"})
    assert made["environments"] == "all"
    pid = await project_id()
    info = await lookup_key(made["key"], None, pid)
    assert info["env"] == "development" and info["project_id"] == pid
    assert set(info["environments"]) >= {"development", "staging", "production"}
    assert (await lookup_key(made["key"], "production", pid))["env"] == "production"
    # The project's id where the environment goes still means the default (how clients named it before).
    assert (await lookup_key(made["key"], pid))["env"] == "development"


async def test_naming_another_project_is_refused(project):
    made = await make(project, {"environments": "all"})
    with pytest.raises(KeyRejected, match="different project"):
        await lookup_key(made["key"], None, "01SOMEONEELSESPROJECT0000")


async def test_a_limited_key_serves_its_one_environment_when_none_is_named(project):
    made = await make(project, {"environments": ["staging"]})
    assert made["environments"] == ["staging"]
    assert (await lookup_key(made["key"]))["env"] == "staging"
    with pytest.raises(KeyRejected, match="does not reach"):
        await lookup_key(made["key"], "development")


async def test_a_key_limited_to_several_without_the_default_must_name_one(project):
    made = await make(project, {"environments": ["staging", "production"]})
    with pytest.raises(KeyRejected, match="name one"):
        await lookup_key(made["key"])
    assert (await lookup_key(made["key"], "production"))["env"] == "production"


async def test_unknown_environment_names_are_refused_when_making_a_key(project):
    with pytest.raises(Exception, match="not an environment of this project"):
        await make(project, {"environments": ["nope"]})


async def test_the_default_is_per_project(project):
    await project.studio.patch(f"{ALL}/envs/staging", json={"is_default": True})
    flagged = await Environment.filter(project_id=await project_id(), is_default=True).values_list(
        "name", flat=True
    )
    assert list(flagged) == ["staging"]
    made = await make(project, {"environments": "all"})
    assert (await lookup_key(made["key"]))["env"] == "staging"


async def test_a_key_whose_environments_are_all_gone_reaches_nothing(project):
    made = await make(project, {"environments": ["staging"]})
    await ApiKey.filter(id=made["id"]).update(environments=["01DELETEDENVIRONMENT00000"])
    with pytest.raises(KeyRejected, match="no longer reaches"):
        await lookup_key(made["key"])


def key_headers(api, env, reaches, scopes=("*",)):
    context = PlatformContext(
        env=env, role="service", key_id="k", scopes=tuple(scopes), environments=tuple(reaches)
    )
    return {CONTEXT_HEADER: issue_context_token(api.settings.internal_secret, context)}


async def test_a_secret_key_manages_every_environment_it_reaches_and_no_other(project):
    headers = key_headers(project, "development", ["development", "staging"])
    assert (await project.http.get(f"{ALL}/envs/staging/keys", headers=headers)).status_code == 200
    refused = await project.http.get(f"{ALL}/envs/production/keys", headers=headers)
    assert refused.status_code == 403 and "does not reach" in refused.text
    listed = await project.http.get(f"{ALL}/envs", headers=headers)
    assert {e["name"] for e in listed.json()["data"]} == {"development", "staging"}


async def test_a_key_cannot_make_or_revoke_keys_beyond_its_reach(project):
    headers = key_headers(project, "development", ["development"])
    wider = await project.http.post(
        f"{DEV}/keys",
        json={"name": "wide", "role": "secret", "environments": "all"},
        headers=headers,
    )
    assert wider.status_code == 403 and "environments it reaches" in wider.text
    mine = await project.http.post(
        f"{DEV}/keys", json={"name": "mine", "role": "secret"}, headers=headers
    )
    assert mine.status_code == 201 and mine.json()["environments"] == ["development"]
    production = await make(project, {"environments": ["production"]})
    revoke = await project.http.post(f"{DEV}/keys/{production['id']}/revoke", headers=headers)
    assert revoke.status_code == 403


async def test_listing_keys_shows_what_reaches_the_environment_or_the_whole_project(project):
    await make(project, {"name": "staging only", "environments": ["staging"]})
    here = (await project.studio.get(f"{DEV}/keys"))["data"]
    assert "staging only" not in {k["name"] for k in here}
    everything = (await project.studio.get(f"{DEV}/keys", params={"scope": "project"}))["data"]
    assert "staging only" in {k["name"] for k in everything}
    assert all("key_hash" not in k and "environment_id" not in k for k in everything)


async def test_a_publishable_key_can_be_read_again_and_a_secret_one_never(project):
    public = await project.studio.post(f"{DEV}/keys", json={"name": "web", "role": "publishable"})
    secret = await make(project, {"name": "server"})
    assert public["key"].startswith("pb_pk_") and secret["key"].startswith("pb_sk_")
    listed = {
        k["name"]: k
        for k in (await project.studio.get(f"{DEV}/keys", params={"scope": "project"}))["data"]
    }
    assert listed["web"]["key"] == public["key"]
    assert listed["server"]["key"] is None
    assert all("publishable_value" not in k for k in listed.values())
    rotated = await project.studio.post(
        f"{DEV}/keys/{public['id']}/rotate", json={"grace_hours": 0}
    )
    again = {
        k["id"]: k
        for k in (await project.studio.get(f"{DEV}/keys", params={"scope": "project"}))["data"]
    }
    assert again[rotated["id"]]["key"] == rotated["key"] != public["key"]


async def test_rotating_keeps_what_the_key_reaches(project):
    made = await make(project, {"environments": ["staging", "production"]})
    rotated = await project.studio.post(f"{DEV}/keys/{made['id']}/rotate", json={"grace_hours": 0})
    assert rotated["environments"] == ["production", "staging"]
    assert (await lookup_key(rotated["key"], "production"))["env"] == "production"


def test_management_paths_may_name_the_environment_as_people_do():
    context = PlatformContext(
        env="acme-development", role="service", environments=("acme-development", "acme-production")
    )
    info = {
        "project_id": "P1",
        "names": {"development": "acme-development", "production": "acme-production"},
    }
    inner = {"path": "/platform/v1/envs/production/keys"}
    assert project_alias(inner, context, info) is True
    assert inner["path"] == "/platform/v1/envs/acme-production/keys"
    # The full name is left alone; a name the key does not reach is left for the gate to refuse.
    for path in ("/platform/v1/envs/acme-production/keys", "/platform/v1/envs/staging/keys"):
        inner = {"path": path}
        project_alias(inner, context, info)
        assert inner["path"] == path
    # The project's id there means the environment the request is served by (the default, when it named none).
    inner = {"path": "/platform/v1/envs/P1/keys"}
    assert (
        project_alias(inner, context, info) is True
        and inner["path"] == "/platform/v1/envs/acme-development/keys"
    )


async def test_file_urls_may_name_the_environment_by_project(project):
    pid = await project_id()
    keys._NAMES.clear()
    assert await keys.full_name("development") == "development"
    assert await keys.full_name(f"{pid}.production") == "production"
    assert await keys.full_name(pid) == "development"
    assert await keys.full_name(f"{pid}.nope") is None
