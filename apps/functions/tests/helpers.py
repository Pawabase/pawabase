"""What several of the tests do."""

from __future__ import annotations


def event(type_="orders.created", id="e1", **more):
    return {
        "id": id,
        "type": type_,
        "source": "tablo",
        "time": "2026-01-01T00:00:00+00:00",
        "actor": "ada@example.com",
        "subject": "7",
        "data": {"resource": "orders", "record": {"id": 7}},
        **more,
    }


async def on(api, name="hello", **trigger):
    reply = await api.manage("POST", f"/functions/{name}/triggers", json=trigger)
    assert reply.status_code == 201, reply.text
    return reply.json()


async def jobs(api, **query):
    return (await api.manage("GET", "/function-jobs", params=query)).json()["data"]
