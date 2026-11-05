"""The Studio API's door: Studio in the browser manages one project with a token Cloud signed for it, and nothing else."""

import httpx
import pytest
from sillo import SilloApp

from pawabase_server.settings import Settings
from pawabase_server.studio_api import StudioRouter, create_studio_api
from tests.studio_api.conftest import MINE, SECRET, THEIRS, bearer, fake_core, gateway, token


@pytest.fixture
async def api():
    settings = Settings(_env_file=None, app_env="testing", studio_api_secret=SECRET)
    core = fake_core(settings)
    core.environments[:] = [
        {"name": "main", "is_default": True, "project_id": MINE},
        {"name": "mine-staging", "is_default": False, "project_id": MINE},
        {"name": "other-prod", "is_default": False, "project_id": THEIRS},
    ]
    entry = StudioRouter(gateway, create_studio_api(SilloApp(), settings, client=core))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=entry), base_url="http://api.test"
    ) as http:
        http.core = core
        yield http


async def test_nothing_answers_without_a_token(api):
    assert (await api.get("/studio/session")).status_code == 401
    assert (await api.get("/studio/api/platform/runtime")).status_code == 401


@pytest.mark.parametrize(
    "bad",
    [
        token(audience="studio"),  # a Studio sign-in link is not an API token
        token(secret="another-secret-entirely-0123456789abcdef"),
        token(ttl=-5),
        token(ttl=24 * 3600),  # a token that lives for a day is a key, not a session
        token(project=""),
        token(project="../etc"),
    ],
)
async def test_a_token_that_is_not_cloud_signed_and_short_lived_is_refused(api, bad):
    assert (await api.get("/studio/session", headers=bearer(bad))).status_code == 401


async def test_the_session_holds_only_the_projects_environments(api):
    answer = await api.get("/studio/session", headers=bearer())
    assert answer.status_code == 200
    body = answer.json()
    assert [e["name"] for e in body["envs"]] == ["main", "mine-staging"]
    assert body["confined"] is True
    assert answer.headers["cache-control"] == "no-store"


async def test_the_bridge_reaches_the_projects_environments_only(api):
    ok = await api.get("/studio/api/platform/envs/main/overview", headers=bearer())
    assert ok.status_code == 200 and ok.json() == {"resources": 2, "version": 3}
    for path in (
        "/studio/api/platform/envs/other-prod/overview",
        "/studio/api/platform/audit",
        "/studio/api/auth/envs/other-prod/users",
        "/studio/api/platform/envs/main/promote",
    ):
        assert (await api.get(path, headers=bearer())).status_code == 403, path


async def test_the_runtime_is_narrowed_to_the_project(api):
    answer = await api.get("/studio/api/platform/runtime", headers=bearer())
    assert [e["name"] for e in answer.json()["environments"]] == ["main", "mine-staging"]


async def test_an_environments_infra_is_not_the_customers_to_set(api):
    answer = await api.patch(
        "/studio/api/platform/envs/main", json={"infra": {"database_url": "x"}}, headers=bearer()
    )
    assert answer.status_code == 403


async def test_a_get_may_carry_the_token_in_the_query_for_an_image(api):
    path = "/studio/api/object/main/avatars/a.png"
    answer = await api.get(path, params={"access_token": token()})
    assert answer.status_code == 200 and answer.content.startswith(b"\x89PNG")
    upload = await api.put(path + "?access_token=" + token(), content=b"x")
    assert upload.status_code == 401


async def test_the_console_ticket_is_for_the_projects_environments(api):
    mine = await api.get("/studio/envs/main/realtime/ticket", headers=bearer())
    assert mine.status_code == 200 and mine.json()["ticket"]
    theirs = await api.get("/studio/envs/other-prod/realtime/ticket", headers=bearer())
    assert theirs.status_code == 403


async def test_the_status_lights_answer(api):
    answer = await api.get("/studio/status", headers=bearer())
    assert answer.status_code == 200
    assert {s["name"] for s in answer.json()["services"]} == {"API", "Sign-in", "Realtime"}


async def test_a_browser_on_another_origin_may_ask(api):
    answer = await api.options(
        "/studio/session",
        headers={
            "Origin": "http://cloud.test",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert answer.status_code < 300
    assert answer.headers["access-control-allow-origin"] in ("*", "http://cloud.test")


async def test_everything_else_is_the_gateways(api):
    assert (await api.get("/rest/v1/things")).status_code == 299
    assert (await api.get("/studiox")).status_code == 299


async def test_a_confined_session_can_make_an_environment_and_it_is_filed_under_its_own_project(
    api,
):
    from pawabase_server.core.context import STUDIO_PROJECT_HEADER

    made = await api.post("/studio/api/platform/envs", json={"name": "preview"}, headers=bearer())
    assert made.status_code == 200
    assert api.core.last_kwargs["headers"] == {STUDIO_PROJECT_HEADER: MINE}

    for method, path in (
        ("get", "/studio/api/platform/envs"),
        ("delete", "/studio/api/platform/envs/main"),
    ):
        assert (await getattr(api, method)(path, headers=bearer())).status_code == 403, path
    # Setting where its data lives is still the hosting service's.
    infra = await api.post(
        "/studio/api/platform/envs",
        json={"name": "x", "infra": {"database_url": "y"}},
        headers=bearer(),
    )
    assert infra.status_code == 403


async def test_an_environment_made_a_moment_ago_is_reachable_at_once(api):
    await api.get(
        "/studio/api/platform/envs/main/overview", headers=bearer()
    )  # the list is read and cached
    api.core.environments.append({"name": "mine-fresh", "is_default": False, "project_id": MINE})

    from pawabase_server.studio_api import scope as scope_module

    scope_module.REFRESH_AFTER = 0.0  # the test does not wait a second
    try:
        seen = await api.get("/studio/api/platform/envs/mine-fresh/overview", headers=bearer())
    finally:
        scope_module.REFRESH_AFTER = 1.0
    assert seen.status_code == 200, seen.text
    assert (
        await api.get("/studio/api/platform/envs/other-prod/overview", headers=bearer())
    ).status_code == 403
