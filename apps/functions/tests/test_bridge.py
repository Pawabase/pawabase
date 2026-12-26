"""What a running function may reach, and as whom."""

from __future__ import annotations

import httpx
import pytest

from functions.calls.running import Call


@pytest.fixture
def calling(api):
    """A call that is running, and a way to ask as it."""

    def begin(**what):
        call = Call("hello", **what)
        api.service.calls.running[call.word] = call

        async def ask(path, method="POST", **kwargs):
            return await api.http.request(method, f"/bridge/{path}", headers={"x-call": call.word, **kwargs.pop("headers", {})}, **kwargs)

        ask.call = call
        return ask

    return begin


async def principal(api, **claims):
    return await api.idhub.kit().principal(api.idhub.token("ada", **claims))


async def test_nothing_answers_without_a_running_call(api):
    for path in ("can", "sql", "cache", "emit", "queue", "caller/rest/v1/orders", "admin/rest/v1/orders"):
        body = {"policy": "x", "text": "select 1", "do": "get", "key": "a", "type": "a.b", "name": "hello"}
        assert (await api.http.post(f"/bridge/{path}", json=body, headers={"x-call": "guess"})).status_code == 401, path


async def test_the_word_stops_working_with_the_call(api):
    await api.make()
    seen = []
    api.runner.during = lambda head: seen.append((head["bridge"]["word"], len(api.service.calls.running)))
    await api.http.get("/functions/v1/hello", headers=api.idhub.headers())
    assert seen[0][1] == 1 and api.service.calls.running == {}


async def test_the_caller_is_passed_on_and_admin_is_only_for_who_may(api, calling):
    ask = calling(authorization="Bearer hers")
    assert (await ask("caller/rest/v1/orders?limit=2", "GET")).json() == {"data": []}
    (sent,) = api.outside.asked
    assert str(sent.url) == "http://tablo:29653/rest/v1/orders?limit=2" and (sent.headers["apikey"], sent.headers["authorization"]) == (
        "pk",
        "Bearer hers",
    )
    assert "x-call" not in sent.headers and "x-pawabase-cause" not in sent.headers
    assert (await ask("admin/rest/v1/orders", "GET")).status_code == 403 and len(api.outside.asked) == 1
    ask = calling(admin=True, authorization="Bearer hers")
    await ask("admin/rest/v1/orders", json={"a": 1})
    assert api.outside.asked[1].headers["apikey"] == "service" and "authorization" not in api.outside.asked[1].headers
    assert api.service.calls.causes[api.outside.asked[1].headers["x-pawabase-cause"]][0] == 0


@pytest.mark.parametrize(
    "path",
    [
        "rest/v1/manage/resources",
        "platform/v1/keys",
        "internal/v1/sql",
        "rest/v1/../manage/x",
        "auth/v1/manage/settings",
        "functions/v1/manage/functions",
        "rest/v1/x/%2e%2e/manage",
    ],
)
async def test_a_function_does_not_manage_the_project(api, calling, path):
    ask = calling(admin=True)
    for way in ("caller", "admin"):
        assert (await ask(f"{way}/{path}", "GET")).status_code in (403, 404), (way, path)
    assert api.outside.asked == []


async def test_admin_reaches_the_apps_users(api, calling):
    assert (await calling(admin=True)("admin/auth/v1/manage/users", "GET")).status_code == 200
    assert (await calling()("caller/auth/v1/manage/users", "GET")).status_code == 403


async def test_policies_are_decided_here(api, calling):
    api.idhub.policies["editors"] = {"role": "editor"}
    for roles, allowed in ((["editor"], True), ([], False)):
        ask = calling(principal=await principal(api, roles=roles))
        assert (await ask("can", json={"policy": "editors"})).json() == {"allowed": allowed}
    assert (await calling()("can", json={"policy": "editors"})).json() == {"allowed": False}
    assert (await calling(principal=await principal(api, roles=["editor"]))("can", json={"policy": "gone"})).json() == {"allowed": False}
    assert api.outside.asked == []


async def test_sql_has_to_be_turned_on_and_says_what_was_wrong(api, calling):
    assert (await calling()("sql", json={"text": "select 1"})).status_code == 403
    api.outside.answer = lambda request: httpx.Response(200, json={"rows": [{"n": 1}], "row_count": 1, "columns": ["n"]})
    assert (await calling(sql=True)("sql", json={"text": "select $1", "params": [1]})).json() == {"rows": [{"n": 1}], "count": 1}
    api.outside.answer = lambda request: httpx.Response(400, json={"error": {"message": 'relation "nope" does not exist'}})
    failed = await calling(sql=True)("sql", json={"text": "select * from nope"})
    assert failed.status_code == 400 and "does not exist" in failed.text


async def test_the_cache(api, calling):
    ask = calling()
    assert (await ask("cache", json={"do": "get", "key": "a"})).json() == {"value": None}
    await ask("cache", json={"do": "set", "key": "a", "value": {"n": [1]}, "ttl": 60})
    assert (await ask("cache", json={"do": "get", "key": "a"})).json() == {"value": {"n": [1]}}
    assert await api.service.redis.keys() == ["functions:cache:a"]  # never a key of the platform's
    assert [(await ask("cache", json={"do": "increment", "key": "hits", "ttl": 60})).json()["value"] for _ in range(3)] == [1, 2, 3]
    await ask("cache", json={"do": "delete", "key": "a"})
    assert (await ask("cache", json={"do": "get", "key": "a"})).json() == {"value": None}


async def test_sending_events_and_queueing_functions(api, calling):
    await api.make()
    ask = calling(principal=await principal(api))
    sent = (await ask("emit", json={"type": "order.paid", "data": {"id": 1}})).json()
    event = api.service.bus.memory[-1]
    assert (event["id"], event["type"], event["actor"]) == (sent["id"], "order.paid", "ada@example.com") and event[
        "cause"
    ] == ask.call.cause
    assert (await ask("emit", json={"type": "Not ok"})).status_code == 422
    assert (await ask("queue", json={"name": "nope"})).status_code == 404
    await ask("queue", json={"name": "hello", "data": {"page": 2}, "delay": 60})
    await ask("queue", json={"name": "hello", "data": {"page": 1}})
    await api.service.worker.drain()
    assert [body for _, body in api.runner.asked] == [b'{"page": 1}'] and api.runner.asked[0][0]["trigger"]["kind"] == "queue"


async def test_only_some_roles_may_call(api):
    await api.make()
    changed = (await api.manage("PATCH", "/functions/hello", json={"access": "user", "roles": ["manager"], "sql": True})).json()
    assert (changed["roles"], changed["sql"], changed["admin"]) == (["manager"], True, False)
    call = lambda **who: api.http.get("/functions/v1/hello", headers=api.idhub.headers(**who))  # noqa: E731
    assert [(await call()).status_code, (await call(user="ada")).status_code, (await call(user="ada", roles=["manager"])).status_code] == [
        401,
        403,
        200,
    ]
    assert api.runner.asked[0][0]["user"]["roles"] == ["manager"]
