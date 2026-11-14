"""A channel rule's limits are enforced, and Studio can see and manage a channel: its subscribers, counters and governing rule.

Everything here rides the existing protocol: refusals are acks with the error names clients already know (``capacity``,
``rate_limited``, ``payload_too_large``), and a removed subscriber gets the ``channel_closed`` message revocation already sends.
"""

from pawabase_server.core.auth import SERVICE_HEADER
from pawabase_server.core.tokens import issue_service_token
from tests.realtime.helpers import connect, context_query, subscribe, token


def studio(settings) -> dict[str, str]:
    return {
        SERVICE_HEADER: issue_service_token(
            settings.internal_secret, issuer="studio", audience="pawabase"
        )
    }


def with_rule(fake, **rule) -> None:
    fake.realtime["channels"].insert(
        0, {"pattern": "room:*", "subscribe": "public", "publish": "public", **rule}
    )


def test_a_full_channel_refuses_the_next_subscriber_with_capacity(make_app):
    client, settings, fake, _ = make_app()
    with_rule(fake, subscription_limit=1, presence=False)
    first, second = connect(client, settings), connect(client, settings)
    first.send_json({"type": "subscribe", "channel": "room:a", "ref": "1"})
    assert first.receive_json()["ok"] is True
    second.send_json({"type": "subscribe", "channel": "room:a", "ref": "2"})
    refused = second.receive_json()
    assert refused["ok"] is False and refused["error"] == "capacity" and refused["limit"] == 1
    # Another channel under the same rule has its own room.
    second.send_json({"type": "subscribe", "channel": "room:b", "ref": "3"})
    assert second.receive_json()["ok"] is True
    first.close()
    second.close()


def test_publishing_faster_than_the_channel_allows_is_rate_limited(make_app):
    client, settings, fake, _ = make_app()
    with_rule(fake, publish_rate_limit=2, presence=False)
    ws = connect(client, settings)
    answers = []
    for n in range(3):
        ws.send_json({"type": "publish", "channel": "room:a", "payload": {"n": n}, "ref": str(n)})
        answers.append(ws.receive_json())
    assert [a["ok"] for a in answers] == [True, True, False]
    assert answers[2]["error"] == "rate_limited"
    ws.close()


def test_a_message_over_the_channel_size_limit_is_refused_even_for_servers(make_app):
    client, settings, fake, _ = make_app()
    with_rule(fake, message_size_limit=20, presence=False)
    ws = connect(client, settings)
    ws.send_json(
        {"type": "publish", "channel": "room:a", "payload": {"text": "x" * 40}, "ref": "big"}
    )
    refused = ws.receive_json()
    assert refused["error"] == "payload_too_large" and refused["limit"] == 20
    ws.send_json({"type": "publish", "channel": "room:a", "payload": {"t": "ok"}, "ref": "small"})
    assert ws.receive_json()["ok"] is True
    ws.close()


def test_http_publish_answers_429_when_rate_limited(make_app):
    client, settings, fake, _ = make_app()
    with_rule(fake, publish_rate_limit=1)
    headers = {**context_query(settings), "Authorization": f"Bearer {token(settings, '7')}"}
    statuses = [
        client.post(
            "/realtime/v1/publish", json={"channel": "room:a", "payload": {}}, headers=headers
        ).status_code
        for _ in range(2)
    ]
    assert statuses == [200, 429]


def test_studio_sees_a_channels_subscribers_counters_and_rule(make_app):
    client, settings, fake, _ = make_app()
    with_rule(fake, description="Chat rooms", history=10)
    ada = connect(client, settings, token(settings, "1"))
    subscribe(ada, "room:a")
    ada.send_json({"type": "publish", "channel": "room:a", "payload": {"hi": 1}, "ref": "p"})
    received = [ada.receive_json() for _ in range(2)]
    assert any(m["type"] == "message" for m in received)

    detail = client.get(
        "/internal/v1/realtime/dev/channels/room:a", headers=studio(settings)
    ).json()
    assert [s["user_id"] for s in detail["subscribers"]] == ["1"]
    assert (
        detail["stats"]["published"] == 1
        and detail["stats"]["delivered"] == 1
        and detail["stats"]["last_at"]
    )
    assert detail["rule"]["pattern"] == "room:*" and detail["rule"]["configured"] is True
    assert detail["rule"]["description"] == "Chat rooms"
    assert [m["payload"] for m in detail["history"]] == [{"hi": 1}]

    # A channel no rule covers is governed by the environment's default policy, and says so.
    other = client.get(
        "/internal/v1/realtime/dev/channels/elsewhere", headers=studio(settings)
    ).json()
    assert other["rule"]["configured"] is False and other["subscribers"] == []

    bad = client.get("/internal/v1/realtime/dev/channels/a%2Fb", headers=studio(settings))
    assert bad.status_code in (404, 422)
    ada.close()


def test_a_channel_that_only_carried_traffic_is_still_listed(make_app):
    client, settings, fake, _ = make_app()
    with_rule(fake)
    headers = {**studio(settings)}
    sent = client.post(
        "/internal/v1/publish",
        json={"channel": "room:quiet", "payload": {}},
        headers={
            **context_query(settings, role="service"),
            SERVICE_HEADER: issue_service_token(
                settings.internal_secret, issuer="api", audience="pawabase"
            ),
        },
    )
    assert sent.status_code == 200
    rows = client.get("/internal/v1/realtime/dev/channels", headers=headers).json()["data"]
    quiet = next(r for r in rows if r["channel"] == "room:quiet")
    assert quiet["subscribers"] == 0 and quiet["published"] == 1
    summary = client.get("/internal/v1/realtime/dev/summary", headers=headers).json()
    assert summary["channels"] == 0  # "active" still means someone is on it


def test_studio_can_remove_one_subscriber_or_clear_a_channel(make_app):
    client, settings, fake, realtime = make_app()
    with_rule(fake, presence=False)
    ada, bob = (
        connect(client, settings, token(settings, "1")),
        connect(client, settings, token(settings, "2")),
    )
    for ws in (ada, bob):
        ws.send_json({"type": "subscribe", "channel": "room:a", "ref": "s"})
        assert ws.receive_json()["ok"] is True

    ada_id = next(c.id for c in realtime.connections.values() if c.user_id == "1")
    removed = client.delete(
        f"/internal/v1/realtime/dev/channels/room:a/subscribers/{ada_id}", headers=studio(settings)
    )
    assert removed.status_code == 200
    closed = ada.receive_json()
    assert closed == {
        "type": "channel_closed",
        "channel": "room:a",
        "reason": "removed by an administrator",
    }
    again = client.delete(
        f"/internal/v1/realtime/dev/channels/room:a/subscribers/{ada_id}", headers=studio(settings)
    )
    assert again.status_code == 404

    cleared = client.delete(
        "/internal/v1/realtime/dev/channels/room:a/subscribers", headers=studio(settings)
    ).json()
    assert cleared == {"channel": "room:a", "removed": 1}
    assert bob.receive_json()["type"] == "channel_closed"
    # Still connected: Bob may subscribe again.
    bob.send_json({"type": "subscribe", "channel": "room:a", "ref": "back"})
    assert bob.receive_json()["ok"] is True
    ada.close()
    bob.close()
