"""The assembled service: plan limits, usage, the internal publish, and who may manage channel rules."""

import asyncio

from pingr.messaging.persistence import store_durable
from pingr.usage.models import UsageCounter

ENV = "development"
RULES = f"/platform/v1/envs/{ENV}/realtime-channels"


async def publish(api, **body):
    return await api.http.post("/realtime/v1/publish", json={"channel": "public:a", "payload": {}, **body}, headers=api.user_headers("1"))


async def test_the_month_of_messages_is_held_to_the_plan(api):
    await api.set_settings({"project_limits": {"max_realtime_messages_per_month": 2}})
    assert [(await publish(api)).status_code for _ in range(3)] == [200, 200, 403]
    refused = (await publish(api)).json()
    assert refused["error"] == "quota_exceeded"
    assert refused["details"] == {"limit": "max_realtime_messages_per_month", "allowed": 2, "used": 2}


async def test_usage_is_counted_without_a_limit_and_reported(api):
    for _ in range(3):
        await publish(api)
    await api.pingr.usage.flush()
    assert (await api.pingr.in_db(lambda: UsageCounter.get(metric="realtime_messages"))).value == 3
    report = (await api.http.get("/internal/v1/realtime/usage", headers=api.secret)).json()
    assert report["realtime_messages"] == 3 and report["connections"] == 0


async def test_the_plan_limits_channels_in_use(api):
    await api.set_settings({"project_limits": {"max_realtime_channels": 1}})
    api.realtime.connections.clear()
    ada, bob = await api.connection("1"), await api.connection("2")
    ada.channels["a"] = {}
    await api.realtime._check_channel_quota(bob, "a")  # already open: not another
    try:
        await api.realtime._check_channel_quota(bob, "b")
    except PermissionError as exc:
        assert "allows 1 realtime channels in use" in str(exc)
    else:
        raise AssertionError("a second channel was allowed")


async def test_two_publishes_of_one_id_at_once_store_one_message(api):
    async def store():
        return await store_durable(ENV, "c", "e", {}, client_msg_id="same", sender=None, retention_seconds=0)

    results = await asyncio.gather(*(api.pingr.in_db(store) for _ in range(5)))
    assert len({row.id for row, _ in results}) == 1 and sum(created for _, created in results) == 1


async def test_services_publish_past_the_rules_in_the_environment_they_name(api):
    body = {"env": "production", "channel": "user:1", "event": "hi", "payload": {"n": 1}}
    assert (await api.http.post("/internal/v1/publish", json=body, headers=api.secret)).status_code == 200
    assert (await api.http.post("/internal/v1/publish", json=body, headers=api.user_headers("1"))).status_code == 401
    rows = (await api.http.get("/internal/v1/realtime/production/channels", headers=api.secret)).json()["data"]
    assert [r["channel"] for r in rows] == ["user:1"]
    bad = await api.http.post("/internal/v1/publish", json={**body, "channel": "a b"}, headers=api.secret)
    assert bad.status_code == 422


async def test_channel_rules_need_a_secret_key_that_reaches_the_environment(api):
    assert (await api.http.get(RULES, headers=api.user_headers("1"))).status_code == 401
    api.kessi.keys["pb_sk_confined"] = {"role": "service", "key_id": "c", "environments": ["production"]}
    confined = {"apikey": "pb_sk_confined", "x-environment": "production"}
    assert (await api.http.get(RULES, headers=confined)).status_code == 403
    assert (await api.http.get("/internal/v1/realtime/development/connections", headers=confined)).status_code == 403


async def test_channel_rules_conflict_change_and_go(api):
    made = await api.http.post(RULES, json={"pattern": "a:*"}, headers=api.secret)
    assert made.status_code == 201 and made.json()["subscribe"] == "authenticated"
    assert (await api.http.post(RULES, json={"pattern": "a:*"}, headers=api.secret)).status_code == 409
    one = f"{RULES}/{made.json()['id']}"
    assert (await api.http.delete(one, headers=api.secret)).status_code == 204
    assert (await api.http.patch(one, json={"history": 1}, headers=api.secret)).status_code == 404
    audits = [e["data"]["action"] for e in api.pingr.events.memory if e["type"] == "audit.recorded"]
    assert audits == ["realtime.channel_added", "realtime.channel_removed"]


async def test_health(api):
    assert (await api.http.get("/healthz")).json()["status"] == "ok"
    api.realtime._draining = True
    assert (await api.http.get("/healthz")).status_code == 503
