"""Resource notifications reach only subscribers allowed to read the row; history is filtered the same way."""

import pytest

NOTES = {
    "name": "notes",
    "fields": [
        {"name": "text", "type": "string", "required": True},
        {"name": "secret", "type": "string", "write_only": True},
    ],
    "owner_field": "owner_id",
    "realtime": True,
    "operations": {
        "list": {"enabled": True, "policy": "owner"},
        "get": {"enabled": True, "policy": "owner"},
        "create": {"enabled": True, "policy": "authenticated"},
        "update": {"enabled": True, "policy": "owner"},
    },
}


async def subscriber(api, user_id):
    return await api.connection(user_id, channels={"resource:notes": {}})


@pytest.fixture
async def notes(api):
    api.tablo.define(NOTES)
    return api


def records(connection):
    return [m["payload"]["record"] for m in connection.peer.received]


async def test_each_subscriber_sees_only_rows_it_may_read(notes):
    api = notes
    ada, bob = await subscriber(api, "1"), await subscriber(api, "2")
    await api.create("notes", "1", text="ada's", secret="s1")
    await api.create("notes", "2", text="bob's")

    assert [r["text"] for r in records(ada)] == ["ada's"]
    assert [r["text"] for r in records(bob)] == ["bob's"]
    assert all("secret" not in r for r in records(ada))  # write-only fields never go out

    history = await api.realtime.history(
        "development", "resource:notes", auth=bob.auth, credential=bob.credential
    )
    assert [m["payload"]["record"]["text"] for m in history] == ["bob's"]
    # Without an identity there is no history for a resource channel at all.
    assert await api.realtime.history("development", "resource:notes") == []


async def test_history_does_not_outlive_lost_access(notes):
    api = notes
    ada = await subscriber(api, "1")
    note = await api.create("notes", "1", text="mine")
    # The row is handed to someone else: Ada's earlier notification must not be replayed to her.
    note["owner_id"] = "2"
    history = await api.realtime.history(
        "development", "resource:notes", auth=ada.auth, credential=ada.credential
    )
    assert history == []


async def test_clients_cannot_publish_on_resource_channels(notes):
    api = notes
    ada = await subscriber(api, "1")
    with pytest.raises(PermissionError):
        await api.realtime.authorize(
            "development", "resource:notes", "publish", auth=ada.auth, credential=ada.credential
        )
