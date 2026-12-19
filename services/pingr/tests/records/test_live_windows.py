"""Live queries over REST: any offset, whoever asks, and a data API that goes away."""

import asyncio

import pytest
from pingr.records import live as live_module

FIELDS = [{"name": "n", "type": "integer"}, {"name": "secret", "type": "string", "write_only": True}, {"name": "owner_id", "type": "string"}]


def define(api, policy, **operations):
    api.tablo.define({"name": "items", "fields": FIELDS, "realtime": True, "operations": {"list": {"enabled": True, "policy": policy}, **operations}})
    for n in range(30):
        api.tablo.rows["items"][str(n)] = {"id": str(n), "n": n, "owner_id": "1" if n % 3 else "2", "secret": "s"}


@pytest.mark.parametrize("offset", [0, 10, 7, 25, 40])
async def test_any_offset_gives_the_same_window_as_a_list(api, offset):
    define(api, "public")
    ada = await api.connection("1")
    result = await api.realtime.live.open(ada, "q", "items", {"sort": "n", "limit": 10, "offset": offset})
    assert [r["n"] for r in result["data"]] == list(range(30))[offset : offset + 10] and result["total"] == 30


@pytest.mark.parametrize("offset", [0, 10, 4])
async def test_a_per_row_policy_filters_the_window_it_was_asked_for(api, offset):
    define(api, {"any": [{"eq": ["$record.owner_id", "$auth.user_id"]}, {"eq": ["$record.owner_id", "nobody"]}]})
    ada = await api.connection("1")
    result = await api.realtime.live.open(ada, "q", "items", {"sort": "n", "limit": 10, "offset": offset})
    assert [r["n"] for r in result["data"]] == [n for n in range(offset, offset + 10) if n % 3] and result["total"] is None


async def test_the_list_is_read_with_the_subscribers_own_credentials(api):
    define(api, "owner")
    ada = await api.connection("1", ip="203.0.113.9")
    result = await api.realtime.live.open(ada, "q", "items", {"sort": "n"})
    assert [r["n"] for r in result["data"]] == [n for n in range(30) if n % 3]
    assert all(r["owner_id"] == "1" for r in result["data"])
    assert ada.token not in repr(ada) and ada.api_key not in repr(ada)


async def test_a_secret_key_reads_a_list_rest_does_not_serve(api):
    define(api, "public", list={"enabled": False})
    server = await api.connection(None, credential={"is_service": True, "role": "service"})
    result = await api.realtime.live.open(server, "q", "items", {"limit": 2, "sort": "n"})
    assert [r["n"] for r in result["data"]] == [0, 1] and "secret" not in result["data"][0]
    with pytest.raises(PermissionError):
        await api.realtime.live.open(await api.connection("1"), "q", "items", {})


async def test_a_rerun_waits_out_a_data_api_that_is_away(api, monkeypatch):
    monkeypatch.setattr(live_module, "RETRY_AFTER", (0.02,) * 50)
    define(api, "public")
    ada = await api.connection("1")
    await api.realtime.live.open(ada, "q", "items", {"limit": 1, "sort": "-n"})
    api.tablo.down = True
    api.tablo.rows["items"]["99"] = {"id": "99", "n": 99, "owner_id": "1"}
    api.realtime.live.changed("development", "items")
    await asyncio.sleep(0.1)
    assert ada.peer.sent == []
    api.tablo.down = False
    async with asyncio.timeout(3):
        while not ada.peer.sent:
            await asyncio.sleep(0.01)
    assert ada.peer.sent[0]["data"][0]["n"] == 99
