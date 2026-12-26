import asyncio
import json

import httpx
import pytest

from functions.deploy.build import BuildFailed, build, problems
from functions.deploy.packages import Packages
from functions.runtime.protocol import Answer
from functions.settings import Settings

from .conftest import ESBUILD


async def test_a_call_reaches_the_code_with_the_request_the_values_and_who_asked(api):
    await api.make(source="export default () => 1", access="user")
    await api.manage("PUT", "/function-values/STRIPE_KEY", json={"value": "sk_1"})
    api.runner.status, api.runner.headers = (
        201,
        [("content-type", "text/plain"), ("set-cookie", "a=1"), ("set-cookie", "b=2"), ("x-mine", "yes")],
    )
    reply = await api.http.post("/functions/v1/hello/orders/7?x=1", content=b"\x00raw", headers=api.idhub.headers(user="ada"))
    assert (reply.status_code, reply.content, reply.headers["x-mine"]) == (201, b"done", "yes")
    assert reply.headers.get_list("set-cookie") == ["a=1", "b=2"] and "x-pawabase-logs" not in reply.headers
    head, body = api.runner.asked[0]
    assert (
        body == b"\x00raw"
        and head["url"] == "https://shop.test/functions/v1/hello/orders/7?x=1"
        and head["path"] == "/orders/7"
        and head["method"] == "POST"
    )
    assert (
        head["env"] == {"PAWABASE_URL": "https://shop.test", "PAWABASE_KEY": "pk", "PAWABASE_PROJECT": "local", "STRIPE_KEY": "sk_1"}
        and head["user"]["id"] == "ada"
    )


@pytest.mark.parametrize("access,none,key,person", [("key", 401, 200, 200), ("user", 401, 401, 200), ("public", 200, 200, 200)])
async def test_who_may_call(api, access, none, key, person):
    await api.make(access=access)
    answers = [
        (await api.http.get("/functions/v1/hello", headers=headers)).status_code
        for headers in ({}, api.idhub.headers(), api.idhub.headers(user="ada"))
    ]
    assert answers == [none, key, person]


async def test_only_a_secret_key_manages_and_the_code_never_gets_it(api):
    await api.make()
    for method, path in (
        ("GET", "/functions"),
        ("GET", "/functions/hello"),
        ("DELETE", "/functions/hello"),
        ("GET", "/function-values"),
        ("POST", "/functions/hello/try"),
    ):
        assert (await api.http.request(method, f"/functions/v1/manage{path}", headers=api.idhub.headers(), json={})).status_code == 401, (
            path
        )
    await api.http.get("/functions/v1/hello", headers=api.idhub.headers(secret=True))
    assert "apikey" not in api.runner.asked[0][0]["headers"]


async def test_values_are_sealed_and_never_shown(api, tmp_path):
    assert (await api.manage("PUT", "/function-values/API_KEY", json={"value": "very-secret"})).status_code == 204
    assert [v["name"] for v in (await api.manage("GET", "/function-values")).json()["data"]] == ["API_KEY"]
    assert "very-secret" not in (await api.manage("GET", "/function-values")).text
    assert b"very-secret" not in b"".join(f.read_bytes() for f in tmp_path.iterdir())
    for name in ("lower", "PAWABASE_URL", "A-B"):
        assert (await api.manage("PUT", f"/function-values/{name}", json={"value": "x"})).status_code == 422
    await api.manage("DELETE", "/function-values/API_KEY")
    assert await api.service.values.all() == {}


async def test_runs_are_kept_with_their_logs(api):
    await api.make()
    await api.http.get("/functions/v1/hello", headers=api.idhub.headers())
    await api.service.settle()
    api.runner.headers.append(("x-pawabase-failed", "1"))
    api.runner.status = 500
    await api.http.get("/functions/v1/hello", headers=api.idhub.headers())
    await api.service.settle()
    runs = (await api.manage("GET", "/functions/hello/runs")).json()["data"]
    assert [(r["status"], r["failed"]) for r in runs] == [(500, True), (200, False)] and runs[1]["logs"] == [["info", "called"]]
    assert len((await api.manage("GET", "/functions/hello/runs?result=failed")).json()["data"]) == 1
    (row,) = (await api.manage("GET", "/functions")).json()["data"]
    assert (row["calls"], row["failures"]) == (2, 1)


async def test_trying_runs_unsaved_code_and_leaves_the_deployed_one(api):
    made = await api.make(source="export default () => 1")
    tried = (await api.manage("POST", "/functions/hello/try", json={"source": "export default () => 2", "body": "{}"})).json()
    assert tried["status"] == 200 and tried["body"] == "done" and "2" in api.runner.asked[0][0]["code"]
    assert (await api.manage("GET", "/functions/hello")).json() == made
    assert (await api.manage("GET", "/functions/hello/runs")).json()["data"] == []


async def test_deploying_deleting_and_names(api):
    await api.make()
    assert (await api.manage("POST", "/functions", json={"name": "hello"})).status_code == 409
    assert (await api.manage("POST", "/functions", json={"name": "manage"})).status_code == 409
    assert (await api.manage("POST", "/functions", json={"name": "Not ok"})).status_code == 422
    await api.http.get("/functions/v1/hello", headers=api.idhub.headers())
    assert (await api.manage("PATCH", "/functions/hello", json={"source": "export default () => 'new'"})).json()["version"] == 2
    await api.http.get("/functions/v1/hello", headers=api.idhub.headers())
    assert "new" in api.runner.asked[1][0]["code"]
    await api.manage("DELETE", "/functions/hello")
    assert (await api.http.get("/functions/v1/hello", headers=api.idhub.headers())).status_code == 404


async def test_a_function_that_used_too_much_memory_says_so(api):
    await api.make()
    api.runner.silent = True
    reply = await api.http.get("/functions/v1/hello", headers=api.idhub.headers())
    assert reply.status_code == 500 and reply.json()["error"] == "function_stopped" and "64 MB" in reply.json()["message"]


async def test_too_many_at_once_wait_and_are_then_refused(api, monkeypatch):
    await api.make()
    monkeypatch.setattr("functions.runtime.manager.WAIT_SECONDS", 0.01)
    api.service.runtime.room = asyncio.Semaphore(0)
    assert (await api.http.get("/functions/v1/hello", headers=api.idhub.headers())).status_code == 503


def test_what_esbuild_says_becomes_a_line_and_a_reason():
    said = '✘ [ERROR] Could not resolve "lodash"\n\n    function.ts:1:14:\n      1 │ import _ from "lodash"\n\n✘ [ERROR] Expected ";" but found "x"\n\n    function.ts:3:4:\n'
    first, second = problems(said)
    assert "lodash" in first["message"] and (first["line"], first["column"]) == (1, 15)
    assert second == {"message": 'Expected ";" but found "x"', "line": 3, "column": 5}


@pytest.mark.skipif(not ESBUILD, reason="needs esbuild")
async def test_typescript_is_built_and_a_mistake_is_named(tmp_path):
    settings, npm = (
        Settings(esbuild=ESBUILD),
        Packages(str(tmp_path), "https://npm.test", transport=httpx.MockTransport(lambda request: httpx.Response(404))),
    )
    made = await build("import { createHash } from 'node:crypto'; export default (a: string) => createHash('md5')", settings, npm)
    assert "string" not in made.code and 'require("node:crypto")' in made.code and made.packages == {}
    with pytest.raises(BuildFailed) as failed:
        await build("export default () => {\n  return (\n}", settings, npm)
    assert failed.value.problems[0]["line"] == 3 and json.dumps(failed.value.problems)
    with pytest.raises(BuildFailed, match='no package called "nope"'):
        await build("import x from 'nope'; export default x", settings, npm)


@pytest.mark.skipif(not ESBUILD, reason="needs esbuild")
async def test_a_function_cannot_take_in_a_file_of_the_machine(tmp_path):
    secret = tmp_path / "secret.json"
    secret.write_text('{"key": "sk_live"}')
    settings = Settings(data=str(tmp_path), esbuild=ESBUILD)
    for path in (str(secret), "/etc/hosts", "../../secret.json"):
        with pytest.raises(BuildFailed):
            await build(f'import x from "{path}"; export default () => x', settings, Packages(settings.data, settings.registry))


async def test_an_earlier_version_can_be_deployed_again(api):
    await api.make(source="export default () => 'one'")
    await api.manage("PATCH", "/functions/hello", json={"source": "export default () => 'two'"})
    await api.manage("PATCH", "/functions/hello", json={"access": "public"})  # not a deploy
    assert [row["version"] for row in (await api.manage("GET", "/functions/hello/versions")).json()["data"]] == [2, 1]
    old = (await api.manage("GET", "/functions/hello/versions/1")).json()
    assert "one" in old["source"] and "code" not in old
    assert (await api.manage("POST", "/functions/hello/versions/1/restore")).json()["version"] == 3
    latest = (await api.manage("GET", "/functions/hello/versions")).json()["data"][0]
    assert (latest["version"], latest["back_to"]) == (3, 1)
    await api.http.get("/functions/v1/hello")
    assert "one" in api.runner.asked[-1][0]["code"]
    assert (await api.manage("POST", "/functions/hello/versions/9/restore")).status_code == 404
    await api.manage("DELETE", "/functions/hello")
    await api.make(source="export default () => 'new'")
    assert [row["version"] for row in (await api.manage("GET", "/functions/hello/versions")).json()["data"]] == [1]


async def test_how_its_runs_went_over_time(api):
    await api.make(access="public")
    assert (await api.manage("GET", "/functions/hello/timeline")).json()["middle"] is None
    for ms in (10, 20, 30):
        await api.service.runs.record("hello", Answer(500 if ms == 30 else 200, [], b"", [], ms == 30, ms))
    said = (await api.manage("GET", "/functions/hello/timeline?hours=24")).json()
    assert sum(bar["total"] for bar in said["data"]) == 3 and sum(bar["failed"] for bar in said["data"]) == 1
    assert (said["middle"], said["slow"]) == (20, 30)
