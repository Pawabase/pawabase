"""The Studio API's door: Studio in the browser manages one project with a token Cloud signed for it, and nothing else."""

import pytest

from tests.control.conftest import MINE, studio_bearer, studio_token


async def test_nothing_answers_without_a_token(studio):
    assert (await studio.get("/studio/session")).status_code == 401
    assert (await studio.get("/studio/api/platform/runtime")).status_code == 401


@pytest.mark.parametrize(
    "bad",
    [
        studio_token(audience="studio"),  # a Studio sign-in link is not an API token
        studio_token(secret="another-secret-entirely-0123456789abcdef"),
        studio_token(ttl=-5),
        studio_token(ttl=24 * 3600),  # a token that lives for a day is a key, not a session
        studio_token(project=""),
        studio_token(project="../etc"),
    ],
)
async def test_a_token_that_is_not_cloud_signed_and_short_lived_is_refused(studio, bad):
    assert (await studio.get("/studio/session", headers=studio_bearer(bad))).status_code == 401


async def test_the_session_holds_only_the_projects_environments(studio):
    answer = await studio.get("/studio/session", headers=studio_bearer())
    assert answer.status_code == 200
    body = answer.json()
    assert [e["name"] for e in body["envs"]] == ["main", "mine-staging", "staging"]
    assert body["confined"] is True
    assert answer.headers["cache-control"] == "no-store"


async def test_the_bridge_reaches_the_projects_environments_only(studio):
    ok = await studio.get("/studio/api/platform/envs/main/overview", headers=studio_bearer())
    assert ok.status_code == 200 and ok.json()["env"] == "main"
    for path in (
        "/studio/api/platform/envs/other-prod/overview",
        "/studio/api/platform/audit",
        "/studio/api/auth/envs/other-prod/users",
        "/studio/api/platform/envs/main/promote",
    ):
        assert (await studio.get(path, headers=studio_bearer())).status_code == 403, path


async def test_the_runtime_is_narrowed_to_the_project(studio):
    answer = await studio.get("/studio/api/platform/runtime", headers=studio_bearer())
    assert [e["name"] for e in answer.json()["environments"]] == ["main", "mine-staging", "staging"]


async def test_an_environments_infra_is_not_the_customers_to_set(studio):
    answer = await studio.patch(
        "/studio/api/platform/envs/main", json={"infra": {"database_url": "x"}}, headers=studio_bearer()
    )
    assert answer.status_code == 403


async def test_a_get_may_carry_the_token_in_the_query_for_an_image(studio, fake):
    fake.files["main"] = {"avatars": {"a.png": b"\x89PNG"}}
    path = "/studio/api/object/main/avatars/a.png"
    answer = await studio.get(path, params={"access_token": studio_token()})
    assert answer.status_code == 200 and answer.content.startswith(b"\x89PNG")
    upload = await studio.put(path + "?access_token=" + studio_token(), content=b"x")
    assert upload.status_code == 401


async def test_the_console_ticket_is_for_the_projects_environments(studio):
    mine = await studio.get("/studio/envs/main/realtime/ticket", headers=studio_bearer())
    assert mine.status_code == 200 and mine.json()["ticket"]
    theirs = await studio.get("/studio/envs/other-prod/realtime/ticket", headers=studio_bearer())
    assert theirs.status_code == 403


async def test_the_status_lights_answer(studio):
    answer = await studio.get("/studio/status", headers=studio_bearer())
    assert answer.status_code == 200
    assert {s["name"] for s in answer.json()["services"]} == {"API", "Sign-in", "Realtime"}


async def test_a_browser_on_another_origin_may_ask(studio):
    answer = await studio.options(
        "/studio/session",
        headers={
            "Origin": "http://cloud.test",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert answer.status_code < 300
    assert answer.headers["access-control-allow-origin"] in ("*", "http://cloud.test")


async def test_everything_else_is_the_gateways(studio):
    assert (await studio.get("/healthz")).status_code == 200
    assert (await studio.get("/studiox")).status_code != 401


async def test_a_confined_session_can_make_an_environment_and_it_is_filed_under_its_own_project(
    studio, fake
):
    made = await studio.post("/studio/api/platform/envs", json={"name": "preview"}, headers=studio_bearer())
    assert made.status_code == 200
    assert fake.last_headers.get("x-pawabase-project") == MINE

    for method, path in (
        ("get", "/studio/api/platform/envs"),
        ("delete", "/studio/api/platform/envs/main"),
    ):
        assert (await getattr(studio, method)(path, headers=studio_bearer())).status_code == 403, path
    # Setting where its data lives is still the hosting service's.
    infra = await studio.post(
        "/studio/api/platform/envs",
        json={"name": "x", "infra": {"database_url": "y"}},
        headers=studio_bearer(),
    )
    assert infra.status_code == 403


async def test_an_environment_made_a_moment_ago_is_reachable_at_once(studio, fake, nesto):
    await studio.get(
        "/studio/api/platform/envs/main/overview", headers=studio_bearer()
    )  # the list is read and cached
    fake.ensure("mine-fresh")
    fake.envs["mine-fresh"]["project_id"] = MINE
    nesto.kit._answers.clear()  # the key's reach is cached; a new environment is on the next resolve

    from nesto.control.studio import scope as scope_module

    scope_module.REFRESH_AFTER = 0.0  # the test does not wait a second
    try:
        seen = await studio.get("/studio/api/platform/envs/mine-fresh/overview", headers=studio_bearer())
    finally:
        scope_module.REFRESH_AFTER = 1.0
    assert seen.status_code == 200, seen.text
    assert (
        await studio.get("/studio/api/platform/envs/other-prod/overview", headers=studio_bearer())
    ).status_code == 403
