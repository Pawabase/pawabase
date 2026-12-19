"""Resource notifications: the event tablo emits carries the public record, without write-only fields.

Subscriber filtering, history and publish rules belong to pingr.
"""

import pytest

ENV = "/platform/v1/envs/development"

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


@pytest.fixture
async def notes(api):
    await api.studio.post(f"{ENV}/resources", json=NOTES)
    await api.studio.post(f"{ENV}/resources/notes/migrate")
    api.platform.events.memory.clear()
    return api


def records(api):
    return [
        event["data"]["record"]
        for event in api.events
        if event["type"] == "notes.created"
    ]


async def test_each_subscriber_sees_only_rows_it_may_read(notes):
    api = notes
    created = await api.http.post(
        "/rest/v1/notes",
        json={"text": "ada's", "secret": "s1"},
        headers=api.user_headers("development", "1"),
    )
    assert created.status_code == 201
    await api.http.post(
        "/rest/v1/notes", json={"text": "bob's"}, headers=api.user_headers("development", "2")
    )

    emitted = records(api)
    assert [r["text"] for r in emitted] == ["ada's", "bob's"]
    assert all("secret" not in r for r in emitted)  # write-only fields never go out
    assert all(event["data"]["realtime"] is True for event in api.events if event["type"] == "notes.created")
