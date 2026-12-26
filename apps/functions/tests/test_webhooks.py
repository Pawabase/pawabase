"""Webhooks both ways: signed, tried again and given up on; checked, kept once and handed to a function."""

from __future__ import annotations

import base64
import hmac
import json
import time

import httpx
import pytest

from functions.events.dispatch import dispatch
from functions.webhooks.incoming import store as received
from functions.webhooks.outgoing import store as sent
from functions.webhooks.signing import signed
from tests.helpers import event


async def hooks(api, method, path, status=None, **kwargs):
    reply = await api.http.request(method, f"/webhooks/v1/manage{path}", headers=api.idhub.headers(secret=True), **kwargs)
    assert status is None or reply.status_code == status, reply.text
    return reply


async def sending(api, **more):
    return (
        await hooks(api, "POST", "/webhooks", 201, json={"name": "crm", "url": "https://crm.test/in", "events": ["orders.*"], **more})
    ).json()


async def due_now(api):
    await api.service.db.sql("UPDATE jobs SET due = 0 WHERE state = 'waiting'")
    await api.service.worker.drain()


async def test_a_message_is_signed_to_the_standard_and_every_try_is_kept(api):
    made = await sending(api, headers={"X-Key": "abc"})
    listed = (await hooks(api, "GET", "/webhooks")).text
    assert made["secret"] not in listed and "abc" not in listed and json.loads(listed)["data"][0]["headers"] == ["X-Key"]
    api.outside.answer = lambda request: httpx.Response(503, text="down")
    await dispatch(api.service, event())
    await dispatch(api.service, event("users.created", "e2"))
    await api.service.worker.drain()
    (sent,) = api.outside.asked
    head = sent.headers
    assert head["webhook-signature"] == signed(made["secret"], "e1", int(head["webhook-timestamp"]), sent.content) and (
        head["webhook-id"],
        head["x-key"],
    ) == ("e1", "abc")
    assert json.loads(sent.content) == {"id": "e1", "type": "orders.created", "timestamp": event()["time"], "data": event()["data"]}
    api.outside.answer = lambda request: httpx.Response(204)
    await due_now(api)
    (row,) = (await hooks(api, "GET", "/webhook-deliveries?webhook=crm")).json()["data"]
    one = (await hooks(api, "GET", f"/webhook-deliveries/{row['id']}")).json()
    assert (
        row["state"] == "done"
        and [(t["status"], t["answer"]) for t in one["tries"]] == [(503, "down"), (204, "")]
        and one["body"]["id"] == "e1"
    )


async def test_a_receiver_can_ask_for_time_and_one_that_is_gone_is_turned_off(api):
    await sending(api)
    api.outside.answer = lambda request: httpx.Response(429, headers={"retry-after": "900"})
    await dispatch(api.service, event())
    await api.service.worker.drain()
    assert (await api.service.jobs.next_due()) - time.time() > 890
    api.outside.answer = lambda request: httpx.Response(410)
    await due_now(api)
    (webhook,) = (await hooks(api, "GET", "/webhooks")).json()["data"]
    assert webhook["enabled"] is False and "410" in webhook["off_reason"]
    assert (await hooks(api, "PATCH", "/webhooks/crm", 200, json={"enabled": True})).json()["off_reason"] is None


async def test_an_address_that_has_been_dead_for_days_is_turned_off(api, monkeypatch):
    await sending(api)
    monkeypatch.setattr(sent, "DEAD_TRIES", 2)
    api.outside.answer = lambda request: httpx.Response(500)
    await dispatch(api.service, event())
    await api.service.worker.drain()
    await api.service.db.sql("UPDATE webhooks SET failing_since = failing_since - 300000")
    await due_now(api)
    assert "three days" in (await api.service.outgoing.get("crm"))["off_reason"]
    assert (await hooks(api, "GET", "/webhook-deliveries")).json()["data"][0]["state"] == "failed"
    await hooks(api, "PATCH", "/webhooks/crm", 200, json={"enabled": True})
    api.outside.answer = lambda request: httpx.Response(200)
    assert (await hooks(api, "POST", "/webhook-deliveries/replay", 202, json={"failed": True, "target": "crm"})).json() == {"count": 1}
    await api.service.worker.drain()
    assert (await hooks(api, "GET", "/webhook-deliveries")).json()["data"][0]["state"] == "done"


async def test_a_new_secret_works_beside_the_old_one_for_a_day(api):
    old = (await sending(api))["secret"]
    new = (await hooks(api, "POST", "/webhooks/crm/secret", 200, json={})).json()["secret"]
    await hooks(api, "POST", "/webhooks/crm/test", 202)
    await api.service.worker.drain()
    (sent,) = api.outside.asked
    id_, at = sent.headers["webhook-id"], int(sent.headers["webhook-timestamp"])
    assert sent.headers["webhook-signature"].split() == [signed(secret, id_, at, sent.content) for secret in (new, old)]
    await hooks(api, "POST", "/webhooks/crm/secret", 200, json={"keep_old": False})
    assert len(api.service.outgoing.secrets(await api.service.outgoing.get("crm"))) == 1


async def test_a_slow_address_keeps_no_other_waiting(api):
    await sending(api)
    await sending(api, name="other")
    for n in range(8):
        await dispatch(api.service, event(id=f"e{n}"))
    taken = await api.service.jobs.take("webhook", 20, 3)
    assert sorted(job["target"] for job in taken) == ["crm"] * 3 + ["other"] * 3 and await api.service.jobs.take("webhook", 20, 3) == []


async def test_a_webhook_does_not_reach_private_addresses_or_send_our_headers(api):
    api.service.settings.private_webhooks = False
    await sending(api, name="inside", url="http://127.0.0.1:38471/x")
    await hooks(api, "POST", "/webhooks/inside/test", 202)
    await api.service.worker.drain()
    (row,) = (await hooks(api, "GET", "/webhook-deliveries")).json()["data"]
    assert row["state"] == "failed" and "private address" in row["error"] and api.outside.asked == []
    await hooks(api, "PATCH", "/webhooks/inside", 422, json={"headers": {"Webhook-Id": "1"}})


# ── received ──


async def taking(api, kind="none", **more):
    return (await hooks(api, "POST", "/incoming-webhooks", 201, json={"name": "in", "kind": kind, "secret": "s3cret", **more})).json()


async def send(api, body, headers=None):
    return await api.http.post("/webhooks/v1/in", content=body, headers=headers or {})


def mac(body, algorithm="sha256", encode=lambda digest: digest.hex()):
    return encode(hmac.new(b"s3cret", body, algorithm).digest())


def b64(digest):
    return base64.b64encode(digest).decode()


def heads(kind, body, at):
    """The headers each sender puts on *body*."""
    return {
        "stripe": lambda: {"stripe-signature": f"t={at},v1={mac(f'{at}.'.encode() + body)},v0=x"},
        "paystack": lambda: {"x-paystack-signature": mac(body, "sha512")},
        "github": lambda: {"x-hub-signature-256": "sha256=" + mac(body), "x-github-event": "issues", "x-github-delivery": "d1"},
        "shopify": lambda: {
            "x-shopify-hmac-sha256": mac(body, encode=b64),
            "x-shopify-topic": "orders/create",
            "x-shopify-webhook-id": "w1",
        },
        "slack": lambda: {"x-slack-request-timestamp": str(at), "x-slack-signature": "v0=" + mac(f"v0:{at}:".encode() + body)},
        "standard": lambda: {
            "webhook-id": "m1",
            "webhook-timestamp": str(at),
            "webhook-signature": "v1,bad " + signed("s3cret", "m1", at, body),
        },
    }[kind]()


@pytest.mark.parametrize("kind, body, type_", [
    ("stripe", {"id": "evt_1", "type": "charge.succeeded"}, "charge.succeeded"), ("paystack", {"event": "charge.success", "data": {"id": 1}}, "charge.success"),
    ("github", {"action": "opened"}, "issues.opened"), ("shopify", {"id": 7}, "orders/create"),
    ("slack", {"type": "event_callback", "event_id": "Ev1", "event": {"type": "message"}}, "message"), ("standard", {"type": "user.created"}, "user.created"),
])  # fmt: skip
async def test_a_message_is_checked_kept_once_and_given_to_the_function(api, kind, body, type_):
    await api.make()
    made = await taking(api, kind, function="hello")
    assert made["url"] == "https://shop.test/webhooks/v1/in" and "s3cret" not in json.dumps(made)
    raw, at = json.dumps(body, indent=1).encode(), int(time.time())
    for _ in range(2):
        reply = await send(api, raw, heads(kind, raw, at))
        assert (reply.status_code, reply.json()) == (200, {"received": True}), reply.text
    assert api.runner.asked == []  # answered before anything ran
    await api.service.worker.drain()
    ((head, got),) = api.runner.asked
    assert got == raw and (head["event"]["type"], head["event"]["data"], head["trigger"]["kind"], head["trigger"]["name"]) == (
        type_,
        body,
        "webhook",
        "in",
    )
    assert (await send(api, raw + b" ", heads(kind, raw, at))).status_code == 401
    refused, taken = (await hooks(api, "GET", "/received-webhooks")).json()["data"]
    assert "does not fit" in refused["refused"] and (taken["state"], taken["repeats"], taken["type"], taken["refused"]) == (
        "done",
        1,
        type_,
        None,
    )


async def test_an_old_message_is_refused_even_when_its_signature_fits(api):
    await taking(api, "stripe")
    body, at = b'{"id":"evt_1"}', int(time.time()) - 600
    assert (await send(api, body, heads("stripe", body, at))).status_code == 401
    assert "five minutes" in (await hooks(api, "GET", "/received-webhooks?result=refused")).json()["data"][0]["refused"]


async def test_slack_is_told_somebody_is_there(api):
    await taking(api, "slack")
    body, at = b'{"type":"url_verification","challenge":"abc"}', int(time.time())
    assert (await send(api, body, heads("slack", body, at))).json() == {"challenge": "abc"}


async def test_a_sender_of_your_own_signs_or_sends_a_token(api):
    await hooks(api, "POST", "/incoming-webhooks", 422, json={"name": "in", "kind": "hmac", "secret": "x"})
    await hooks(api, "POST", "/incoming-webhooks", 422, json={"name": "in", "kind": "stripe"})
    await taking(
        api, "hmac", options={"header": "X-Sign", "algorithm": "sha512", "encoding": "base64", "prefix": "v=", "id_header": "X-Id"}
    )
    good = {"x-sign": "v=" + mac(b"hi", "sha512", b64)}
    for id_ in ("1", "1", "2"):
        assert (await send(api, b"hi", {**good, "x-id": id_})).status_code == 200
    assert len((await hooks(api, "GET", "/received-webhooks")).json()["data"]) == 2
    await hooks(api, "PATCH", "/incoming-webhooks/in", 200, json={"kind": "token", "options": {"header": "X-Token"}})
    assert [(await send(api, b"{}", {"x-token": word})).status_code for word in ("s3cret", "wrong", "s3cret")] == [
        200,
        401,
        200,
    ]  # the same body twice is two messages
    row = (await hooks(api, "GET", "/received-webhooks?result=kept")).json()["data"][0]
    assert "s3cret" not in (await hooks(api, "GET", f"/received-webhooks/{row['id']}")).text


async def test_one_that_is_off_asks_to_be_sent_again_and_a_run_can_be_done_again(api):
    await api.make()
    await taking(api, "none", function="hello")
    await hooks(api, "PATCH", "/incoming-webhooks/in", 200, json={"enabled": False})
    reply = await send(api, b"{}")
    assert (reply.status_code, reply.headers["retry-after"]) == (503, "3600")
    await hooks(api, "PATCH", "/incoming-webhooks/in", 200, json={"enabled": True})
    assert (await send(api, b"x" * (1024 * 1024 + 1))).status_code == 413 and (
        await api.http.post("/webhooks/v1/nobody")
    ).status_code == 404
    api.runner.status = 500
    await send(api, b"a=1&b=2", {"content-type": "application/x-www-form-urlencoded"})
    await api.service.worker.drain()
    (row,) = (await hooks(api, "GET", "/received-webhooks")).json()["data"]
    assert (row["state"], row["attempts"], row["status"]) == ("waiting", 1, 500)
    api.runner.status = 200
    await due_now(api)
    await hooks(api, "POST", f"/received-webhooks/{row['id']}/again", 202)
    await api.service.worker.drain()
    assert len(api.runner.asked) == 3 and api.runner.asked[-1][0]["event"]["data"] == {"a": "1", "b": "2"}
    await hooks(api, "POST", f"/received-webhooks/{row['id']}/again", 202, json={"data": {"a": 3}})
    await api.service.worker.drain()
    assert api.runner.asked[-1][0]["event"]["data"] == {"a": 3}
    whole = (await hooks(api, "GET", f"/received-webhooks/{row['id']}")).json()
    assert [(len(r["tries"]), r["by_hand"]) for r in whole["runs"]] == [(1, True), (1, True), (2, False)] and whole["data"] == {
        "a": "1",
        "b": "2",
    }
    assert (await hooks(api, "POST", "/received-webhooks/replay", 202, json={"ids": [row["id"]]})).json() == {"count": 1}
    assert (await hooks(api, "GET", "/received-webhooks/timeline")).json()["data"][0]["total"] == 1


async def test_only_the_latest_messages_are_kept_and_never_one_that_waits(api, monkeypatch):
    await api.make()
    await taking(api, "none", function="hello")
    monkeypatch.setattr(received, "KEEP_RECEIVED", 2)
    await send(api, b"first")
    await api.service.db.sql("UPDATE incoming SET function = NULL")
    for _ in range(4):
        await send(api, b"later")
    await api.service.db.together(api.service.incoming.prune)
    assert [row["id"] for row in (await hooks(api, "GET", "/received-webhooks")).json()["data"]] == [5, 4, 1]


async def test_one_made_without_its_secret_stays_off_until_it_has_one(api):
    made = (await hooks(api, "POST", "/incoming-webhooks", 201, json={"name": "in", "kind": "paystack", "enabled": False})).json()
    assert not made["has_secret"]
    await hooks(api, "PATCH", "/incoming-webhooks/in", 422, json={"enabled": True})
    await hooks(api, "PATCH", "/incoming-webhooks/in", 200, json={"secret": "s3cret"})
    on = (await hooks(api, "PATCH", "/incoming-webhooks/in", 200, json={"enabled": True})).json()
    assert on["has_secret"] and on["enabled"] and on == (await hooks(api, "GET", "/incoming-webhooks/in", 200)).json()


async def test_only_a_secret_key_manages_webhooks(api):
    for path in ("/webhooks", "/webhook-deliveries", "/incoming-webhooks", "/received-webhooks"):
        assert (await api.http.get(f"/webhooks/v1/manage{path}", headers=api.idhub.headers())).status_code == 401
    assert (
        "POST /webhooks/v1/{name}"
        in (await api.http.get("/internal/v1/open-routes", headers=api.idhub.headers(secret=True))).json()["routes"]
    )
