"""Live queries: the result of a REST-style query, sent again whenever it changes, and only ever what the caller's list policy allows."""

import asyncio

import pytest

from pawabase_server.core.tokens import issue_user_token
from pawabase_server.realtime.connection import Connection
from pawabase_server.realtime.identity import identify
from pawabase_server.realtime.live import QueryError

ENV = "/platform/v1/envs/development"

TASKS = {
    "name": "tasks",
    "fields": [
        {"name": "title", "type": "string", "required": True},
        {"name": "done", "type": "boolean"},
        {"name": "rank", "type": "integer"},
        {"name": "secret", "type": "string", "write_only": True},
    ],
    "owner_field": "owner_id",
    "realtime": True,
    "operations": {
        "list": {"enabled": True, "policy": "owner"},
        "get": {"enabled": True, "policy": "owner"},
        "create": {"enabled": True, "policy": "authenticated"},
        "update": {"enabled": True, "policy": "owner"},
        "delete": {"enabled": True, "policy": "owner"},
    },
}


class Peer:
    def __init__(self, name):
        self.id = name
        self.sent = []

    def offer(self, envelope):
        return True

    async def send(self, message):
        self.sent.append(message)


def client(api, user_id, credential=None):
    token = issue_user_token(
        api.settings.jwt_master_secret,
        env="development",
        user_id=user_id,
        jti=f"j{user_id}",
        session_id="s",
    )
    identity = identify(token, api.settings.jwt_master_secret, "development")
    connection = Connection(
        peer=Peer(user_id),
        env="development",
        user_id=user_id,
        role="authenticated",
        auth=identity.auth,
        credential=credential or {"kind": "publishable"},
    )
    api.platform.realtime.connections[connection.id] = connection
    return connection


def updates(connection, query_id="q"):
    return [
        m
        for m in connection.peer.sent
        if m.get("type") == "query_result" and m.get("id") == query_id
    ]


async def settle():
    await asyncio.sleep(0.15)


@pytest.fixture
async def tasks(api):
    await api.studio.post(f"{ENV}/resources", json=TASKS)
    await api.studio.post(f"{ENV}/resources/tasks/migrate")
    api.platform.realtime.live.debounce = 0.01
    return api


async def create(api, user_id, **fields):
    response = await api.http.post(
        "/rest/v1/tasks", json=fields, headers=api.user_headers("development", user_id)
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_each_caller_gets_its_own_result_and_updates_follow_writes(tasks):
    api = tasks
    live = api.platform.realtime.live
    ada, bob = client(api, "1"), client(api, "2")
    await create(api, "1", title="ada first", rank=2)
    first = await live.open(ada, "q", "tasks", {"sort": "rank"})
    assert [r["title"] for r in first["data"]] == ["ada first"]
    assert (await live.open(bob, "q", "tasks", {"sort": "rank"}))["data"] == []

    await create(api, "1", title="ada second", rank=1, secret="s")
    await create(api, "2", title="bob's", rank=5)
    await settle()
    latest = updates(ada)[-1]
    assert [r["title"] for r in latest["data"]] == [
        "ada second",
        "ada first",
    ]  # sorted by rank, as asked
    assert all("secret" not in r for r in latest["data"])  # write-only fields never go out
    assert [r["title"] for r in updates(bob)[-1]["data"]] == ["bob's"]  # never Ada's rows
    summary = api.platform.realtime.environment_summary("development")
    assert (
        summary["live_queries"] == 2 and summary["counters"]["live_query_updates"] >= 2
    )  # what Studio's Realtime page shows


async def test_filters_and_edits_move_rows_in_and_out(tasks):
    api = tasks
    live = api.platform.realtime.live
    ada = client(api, "1")
    task = await create(api, "1", title="write docs", done=False)
    opened = await live.open(ada, "open", "tasks", {"filter": {"done": "eq.false"}})
    assert [r["title"] for r in opened["data"]] == ["write docs"]

    edited = await api.http.patch(
        f"/rest/v1/tasks/{task['id']}",
        json={"done": True},
        headers=api.user_headers("development", "1"),
    )
    assert edited.status_code == 200
    await settle()
    assert updates(ada, "open")[-1]["data"] == []  # done now: no longer matches the filter

    await create(api, "1", title="ship it", done=False)
    await settle()
    assert [r["title"] for r in updates(ada, "open")[-1]["data"]] == ["ship it"]

    gone = await api.http.delete(
        f"/rest/v1/tasks/{updates(ada, 'open')[-1]['data'][0]['id']}",
        headers=api.user_headers("development", "1"),
    )
    assert gone.status_code in (200, 204)
    await settle()
    assert updates(ada, "open")[-1]["data"] == []


async def test_nothing_is_sent_when_the_visible_result_did_not_change(tasks):
    api = tasks
    live = api.platform.realtime.live
    ada = client(api, "1")
    await create(api, "1", title="mine")
    await live.open(ada, "q", "tasks", {})
    before = len(updates(ada))
    await create(
        api, "2", title="someone else's"
    )  # a change to the resource, but not to what Ada can see
    await settle()
    assert len(updates(ada)) == before


async def test_a_burst_of_writes_is_one_rerun(tasks):
    api = tasks
    live = api.platform.realtime.live
    live.debounce = 0.2
    ada = client(api, "1")
    await live.open(ada, "q", "tasks", {})
    for n in range(5):
        await create(api, "1", title=f"t{n}")
    await asyncio.sleep(0.6)
    sent = updates(ada)
    assert 1 <= len(sent) <= 2
    assert len(sent[-1]["data"]) == 5


async def test_refusals(tasks):
    api = tasks
    live = api.platform.realtime.live
    ada = client(api, "1")
    with pytest.raises(QueryError):
        await live.open(ada, "q", "nothing", {})
    with pytest.raises(QueryError):
        await live.open(
            ada, "q", "tasks", {"filter": {"secret": "eq.s"}}
        )  # write-only fields can't be probed
    with pytest.raises(QueryError):
        await live.open(ada, "q", "tasks", {"filter": {"nope": "eq.1"}})
    with pytest.raises(QueryError):
        await live.open(ada, "q", "tasks", {"limit": 100000})
    with pytest.raises(QueryError):
        await live.open(ada, "q", "tasks", {"group_by": "x"})
    keyed = client(api, "3", credential={"kind": "publishable", "scopes": ["storage:read"]})
    with pytest.raises(PermissionError):
        await live.open(keyed, "q", "tasks", {})


async def test_a_resource_must_broadcast_its_changes(tasks):
    api = tasks
    quiet = {**TASKS, "name": "quiet", "realtime": False}
    await api.studio.post(f"{ENV}/resources", json=quiet)
    await api.studio.post(f"{ENV}/resources/quiet/migrate")
    with pytest.raises(QueryError, match="Broadcast changes"):
        await api.platform.realtime.live.open(client(api, "1"), "q", "quiet", {})


async def test_limits_closing_and_disconnecting(tasks):
    api = tasks
    realtime = api.platform.realtime
    live = realtime.live
    live.max_per_connection = 2
    ada = client(api, "1")
    await live.open(ada, "a", "tasks", {})
    await live.open(ada, "b", "tasks", {})
    await live.open(ada, "a", "tasks", {"sort": "-rank"})  # replacing one is not another
    with pytest.raises(PermissionError):
        await live.open(ada, "c", "tasks", {})
    assert live.close(ada, "a") is True
    assert live.close(ada, "a") is False
    await realtime.disconnect(ada)
    assert live.held(ada) == []


async def test_over_the_wire(tasks):
    import json

    from pawabase_server.realtime.protocol.session import Session

    api = tasks
    ada = client(api, "1")
    await create(api, "1", title="hello")
    session = Session(api.platform.realtime, ada)
    await session.receive(
        json.dumps(
            {"type": "query", "ref": 1, "id": "q", "resource": "tasks", "query": {"sort": "-rank"}}
        )
    )
    ack, first = ada.peer.sent[-2:]
    assert ack == {"type": "ack", "ref": 1, "ok": True, "id": "q"}
    assert first["type"] == "query_result" and [r["title"] for r in first["data"]] == ["hello"]
    await session.receive(
        json.dumps(
            {
                "type": "query",
                "ref": 2,
                "id": "bad",
                "resource": "tasks",
                "query": {"limit": "lots"},
            }
        )
    )
    assert ada.peer.sent[-1]["ok"] is False and ada.peer.sent[-1]["error"] == "bad_request"
    await session.receive(json.dumps({"type": "unquery", "ref": 3, "id": "q"}))
    assert api.platform.realtime.live.held(ada) == []
