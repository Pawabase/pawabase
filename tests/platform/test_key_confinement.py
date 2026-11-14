"""An environment's API key manages that environment and nothing else, including through routes with no environment in the path.

On a shared server every customer's environment lives side by side, so a key that reached a server-wide route could list the
others, read their audit log, or change the server. These routes are Studio's and the operator's; a key is refused there, or gets
an answer narrowed to its own environment.
"""

import pytest

from pawabase_server.db.models import AuditEntry

ALL = "/platform/v1"


@pytest.fixture
async def two(api):
    """Two environments: ours (development) and someone else's."""
    names = {e["name"] for e in (await api.studio.get(f"{ALL}/envs"))["data"]}
    if "someone-else" not in names:
        await api.studio.post(f"{ALL}/envs", json={"name": "someone-else"})
    return api


def key(api, env="development"):
    """A secret key for *env*, as the gateway hands it on."""
    return api.context_headers(env, role="service")


async def test_a_key_lists_only_its_own_environment(two):
    answer = await two.http.get(f"{ALL}/envs", headers=key(two))
    assert answer.status_code == 200
    assert [e["name"] for e in answer.json()["data"]] == ["development"]
    # Studio and the operator still see every environment.
    everyone = {e["name"] for e in (await two.studio.get(f"{ALL}/envs"))["data"]}
    assert {"development", "someone-else"} <= everyone


async def test_a_key_reads_only_its_own_audit_log(two):
    await AuditEntry.create(
        env="someone-else", actor="them", action="secret.set", target="THEIR_SECRET", details={}
    )
    await AuditEntry.create(
        env="development", actor="us", action="secret.set", target="OUR_SECRET", details={}
    )
    for params in ({}, {"env": "someone-else"}):
        answer = await two.http.get(f"{ALL}/audit", params=params, headers=key(two))
        assert answer.status_code == 200
        rows = answer.json()["data"]
        assert rows and {row["env"] for row in rows} == {"development"}
        assert "THEIR_SECRET" not in {row["target"] for row in rows}
    export = await two.http.get(
        f"{ALL}/audit/export", params={"env": "someone-else"}, headers=key(two)
    )
    assert (
        export.status_code == 200
        and "THEIR_SECRET" not in export.text
        and "OUR_SECRET" in export.text
    )


@pytest.mark.parametrize(
    "method,path,body",
    [
        ("POST", "/envs", {"name": "made-by-a-key"}),
        ("POST", "/blueprints/apply", {"blueprint": {}, "environment": "x"}),
        ("POST", "/code/reload", None),
        ("GET", "/runtime", None),
        ("GET", "/usage", None),
        ("GET", "/workers", None),
        ("GET", "/cache", None),
        ("GET", "/capacity", None),
        ("GET", "/overview", None),
    ],
)
async def test_a_key_cannot_reach_the_whole_server(two, method, path, body):
    answer = await two.http.request(method, f"{ALL}{path}", json=body, headers=key(two))
    assert answer.status_code == 403, (path, answer.status_code, answer.text)
    assert "manages that environment only" in answer.text


async def test_a_key_still_reads_catalogues_and_validates_flows(two):
    for path in ("/blocks", "/retry-policies", "/key-scopes"):
        assert (await two.http.get(f"{ALL}{path}", headers=key(two))).status_code == 200, path
    checked = await two.http.post(
        f"{ALL}/flows/validate", json={"nodes": [], "edges": []}, headers=key(two)
    )
    assert checked.status_code == 200


async def test_a_key_is_still_held_to_its_environment_in_the_path(two):
    mine = await two.http.get(f"{ALL}/envs/development/resources", headers=key(two))
    theirs = await two.http.get(f"{ALL}/envs/someone-else/resources", headers=key(two))
    assert mine.status_code == 200
    assert theirs.status_code == 403 and "does not reach this environment" in theirs.text


async def test_studio_keeps_the_whole_server(two):
    for path in ("/overview", "/workers", "/capacity", "/audit"):
        await two.studio.get(f"{ALL}{path}")  # raises on a refusal
