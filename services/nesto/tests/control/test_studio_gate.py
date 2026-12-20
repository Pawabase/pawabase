"""The Studio API's door: Studio in the browser manages one project with a token Cloud signed for it, and nothing else."""

import pytest

from tests.control.conftest import studio_bearer, studio_token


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


async def test_the_session_is_the_project(studio):
    answer = await studio.get("/studio/session", headers=studio_bearer())
    assert answer.status_code == 200
    body = answer.json()
    assert body["runtime"]["project"] and body["confined"] is True
    assert answer.headers["cache-control"] == "no-store"


async def test_the_bridge_reaches_the_project_and_nothing_else(studio):
    ok = await studio.get("/studio/api/platform/overview", headers=studio_bearer())
    assert ok.status_code == 200, ok.text
    for path in ("/studio/api/unknown/x", "/studio/api/platform/../keys"):
        assert (await studio.get(path, headers=studio_bearer())).status_code == 403, path


async def test_the_projects_infra_is_not_the_customers_to_set(studio):
    answer = await studio.patch(
        "/studio/api/platform/settings", json={"infra": {"database_url": "x"}}, headers=studio_bearer()
    )
    assert answer.status_code == 403


async def test_a_get_may_carry_the_token_in_the_query_for_an_image(studio, fake):
    fake.files["development"] = {"avatars": {"a.png": b"\x89PNG"}}
    path = "/studio/api/object/avatars/a.png"
    answer = await studio.get(path, params={"access_token": studio_token()})
    assert answer.status_code == 200 and answer.content.startswith(b"\x89PNG")
    upload = await studio.put(path + "?access_token=" + studio_token(), content=b"x")
    assert upload.status_code == 401


async def test_the_console_ticket_is_for_the_project(studio):
    mine = await studio.get("/studio/realtime/ticket", headers=studio_bearer())
    assert mine.status_code == 200 and mine.json()["ticket"]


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
