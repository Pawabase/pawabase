"""The Sendly client: what it sends, how it reads Sendly's answers, and that the key never leaks."""

import json

import httpx
import pytest

from pawabase_server.infra import sendly
from pawabase_server.infra.sendly import SendlyClient, key_mode

KEY = "sk_live_unit-test-key-0123456789"


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(sendly, "BACKOFF", 0)


def client(handler, key=KEY):
    return SendlyClient(key, transport=httpx.MockTransport(handler))


def answer(status, body, headers=None):
    return httpx.Response(status, json=body, headers=headers or {"x-request-id": "req_1"})


async def test_a_send_posts_the_message_with_tracking_off_and_an_idempotency_key():
    seen = {}

    def handler(request):
        seen["auth"] = request.headers["authorization"]
        seen["idem"] = request.headers["idempotency-key"]
        seen["type"] = request.headers.get("content-type")
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return answer(202, {"id": "m-1", "accepted": 2, "skipped": 0, "status": "queued"})

    result = await client(handler).send_email(
        to=["a@example.com", "b@example.com"],
        subject="Hello",
        body="plain",
        html_body="<p>html</p>",
        from_email="Acme <hello@acme.test>",
        reply_to="owner@acme.test",
        cc=["c@example.com"],
        idempotency_key="log-1",
    )
    assert result.success and result.message_id == "m-1"
    assert result.provider_response["accepted"] == 2
    assert result.provider_response["mode"] == "live"
    assert seen["url"] == "https://api.sendlyai.com/v1/messages"
    assert seen["type"] == "application/json"
    assert seen["auth"] == f"Bearer {KEY}"
    assert seen["idem"] == "log-1"
    body = seen["body"]
    assert body["channel"] == "email"
    assert body["tracking"] is False  # sign-in and reset links must reach the reader unchanged
    assert body["from"] == "Acme <hello@acme.test>"
    assert body["replyTo"] == "owner@acme.test"
    assert body["cc"] == ["c@example.com"]
    assert body["html"] == "<p>html</p>" and body["text"] == "plain"


async def test_attachments_are_sent_as_base64():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return answer(202, {"id": "m-2", "accepted": 1, "skipped": 0})

    await client(handler).send_email(
        to=["a@example.com"],
        subject="Receipt",
        body="x",
        attachments=[{"filename": "r.pdf", "content": b"%PDF", "content_type": "application/pdf"}],
    )
    assert seen["body"]["attachments"] == [
        {"filename": "r.pdf", "content": "JVBERg==", "contentType": "application/pdf"}
    ]


async def test_a_send_to_only_suppressed_addresses_is_reported_as_suppressed():
    def handler(request):
        return answer(202, {"id": "m-3", "accepted": 0, "skipped": 1, "status": "queued"})

    result = await client(handler).send_email(to=["gone@example.com"], subject="s", body="b")
    assert result.success
    assert result.provider_response["suppressed"] is True


@pytest.mark.parametrize(
    ("status", "body", "expected"),
    [
        (402, {"code": "credits_exhausted", "message": "no credit"}, "no credit left"),
        (401, {"message": "Unauthorized"}, "did not accept the API key"),
        (403, {"message": "missing scope messages:send"}, "not allowed"),
        (429, {"message": "cap"}, "sending limit"),
        (
            400,
            {"code": "invalid_request", "message": "to should not be empty"},
            "to should not be empty",
        ),
        (
            400,
            {"message": ["from must be an email", "subject required"]},
            "from must be an email; subject required",
        ),
    ],
)
async def test_a_refusal_becomes_a_sentence_a_person_can_act_on(status, body, expected):
    result = await client(lambda request: answer(status, body)).send_email(
        to=["a@example.com"], subject="s", body="b"
    )
    assert not result.success
    assert expected in result.error
    assert KEY not in result.error and KEY not in json.dumps(result.provider_response)
    assert result.provider_response["request_id"] == "req_1"


async def test_a_server_error_is_retried_and_the_retry_carries_the_same_idempotency_key():
    keys = []

    def handler(request):
        keys.append(request.headers["idempotency-key"])
        if len(keys) < 3:
            return answer(503, {"message": "busy"})
        return answer(202, {"id": "m-4", "accepted": 1, "skipped": 0})

    result = await client(handler).send_email(to=["a@example.com"], subject="s", body="b")
    assert result.success and result.message_id == "m-4"
    assert len(keys) == 3 and len(set(keys)) == 1


async def test_a_bad_request_is_not_retried():
    calls = []

    def handler(request):
        calls.append(1)
        return answer(400, {"message": "no body"})

    await client(handler).send_email(to=["a@example.com"], subject="s", body="")
    assert len(calls) == 1


async def test_an_unreachable_sendly_fails_the_send_without_raising():
    def handler(request):
        raise httpx.ConnectError("down", request=request)

    result = await client(handler).send_email(to=["a@example.com"], subject="s", body="b")
    assert not result.success
    assert "could not be reached" in result.error
    assert KEY not in result.error


async def test_an_sms_goes_out_on_the_same_endpoint():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return answer(202, {"id": "s-1", "accepted": 1, "skipped": 0, "status": "sent"})

    result = await client(handler).send_sms(
        to=["+2348012345678"], text="Your code is 482913", sender_id="ACME"
    )
    assert result.success
    assert seen["body"] == {
        "channel": "sms",
        "to": ["+2348012345678"],
        "text": "Your code is 482913",
        "from": "ACME",
    }


def test_the_key_is_never_shown():
    assert KEY not in repr(SendlyClient(KEY))
    assert "live" in repr(SendlyClient(KEY))


@pytest.mark.parametrize(
    ("key", "mode"),
    [
        ("sk_live_x", "live"),
        ("sk_test_x", "test"),
        ("whatever", "unknown"),
        ("", "unknown"),
        (None, "unknown"),
    ],
)
def test_the_mode_comes_from_the_key(key, mode):
    assert key_mode(key) == mode


async def test_a_working_key_lists_the_domains_it_can_send_from():
    def handler(request):
        assert request.method == "GET" and request.url.path == "/v1/domains"
        return answer(
            200,
            {
                "data": [
                    {"domain": "acme.test", "status": "verified"},
                    {"domain": "new.test", "status": "pending"},
                ]
            },
        )

    out = await client(handler).check()
    assert out["ok"] and out["mode"] == "live"
    assert out["domains"] == [
        {"domain": "acme.test", "verified": True},
        {"domain": "new.test", "verified": False},
    ]


async def test_a_send_only_key_is_valid_even_though_it_cannot_list_domains():
    out = await client(lambda request: answer(403, {"message": "scope"})).check()
    assert out["ok"] and out["domains"] == []
    assert "can send" in out["note"]


async def test_a_revoked_key_is_reported():
    out = await client(lambda request: answer(401, {"message": "no"})).check()
    assert not out["ok"] and "API key" in out["error"]


async def test_a_key_that_is_not_a_sendly_key_is_refused_before_any_call():
    def handler(request):
        raise AssertionError("no request should be made")

    assert not (await client(handler, key="smtp-password").check())["ok"]
    assert not (await client(handler, key="").check())["ok"]
