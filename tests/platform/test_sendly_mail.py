"""Sendly as the mail system: which provider an environment gets, what goes out, and what Sendly reports back."""

import hashlib
import hmac
import json
import time
from functools import partial
from types import SimpleNamespace

import httpx
import pytest

from pawabase_server.db.models import MailLog
from pawabase_server.infra import mail as mail_module
from pawabase_server.infra.mail import MailManager
from pawabase_server.infra.sendly import SendlyClient
from pawabase_server.settings import Settings

ENV = "/platform/v1/envs/development"
PLATFORM_KEY = "sk_test_pawabase-default-key"
PLATFORM_SECRET = "whsec-platform"
OWN_KEY = "sk_live_the-owners-own-key"


# ── which provider ───────────────────────────────────────────────────────


def manager(**settings):
    platform = SimpleNamespace(
        settings=Settings(_env_file=None, app_env="testing", **settings),
        env_setting=lambda state, key, default=None: default,
        resolve_value=lambda state, value: (
            state.secret_values.get(value[9:], "")
            if isinstance(value, str) and value.startswith("secret://")
            else value
        ),
    )
    return MailManager(platform)


def environment(mail=None, **secrets):
    return SimpleNamespace(
        env_name="development", infra={"mail": mail} if mail else {}, secret_values=secrets
    )


def test_an_environment_with_nothing_set_up_uses_pawabases_sendly_account():
    mails = manager(sendly_key=PLATFORM_KEY, sendly_from="Pawabase <no-reply@pawabase.test>")
    state = environment()
    assert mails.provider(state) == "pawabase"
    assert mails.transport(state) == "sendly"
    info = mails.describe(state)
    assert info["transport"] == "sendly" and info["configured"] is True
    assert info["sendly"]["mode"] == "test"
    assert info["sendly"]["source"] == "pawabase"
    assert PLATFORM_KEY not in json.dumps(info)


def test_without_a_sendly_key_pawabases_smtp_service_is_still_the_default():
    mails = manager(mail_host="smtp.example.test")
    assert mails.provider(environment()) == "pawabase"
    assert mails.transport(environment()) == "smtp"


def test_with_nothing_at_all_no_mail_is_sent():
    assert manager().provider(environment()) == "none"


def test_an_environments_own_smtp_beats_pawabases_sendly():
    mails = manager(sendly_key=PLATFORM_KEY)
    state = environment({"host": "smtp.theirs.test", "port": 587})
    assert mails.provider(state) == "own"
    assert mails.transport(state) == "smtp"


def test_an_environment_can_bring_its_own_sendly_account():
    mails = manager(sendly_key=PLATFORM_KEY)
    state = environment(
        {"kind": "sendly", "api_key": "secret://SENDLY", "from": "Acme <hi@acme.test>"},
        SENDLY=OWN_KEY,
    )
    assert mails.provider(state) == "sendly"
    assert mails.transport(state) == "sendly"
    info = mails.describe(state)
    assert info["sendly"] == {
        "mode": "live",
        "from": "Acme <hi@acme.test>",
        "reply_to": "",
        "source": "saved",
        "webhook": False,
    }
    assert OWN_KEY not in json.dumps(info)
    assert mails.sendly_client(state)._key == OWN_KEY


def test_a_sendly_block_whose_key_is_missing_sends_nothing_rather_than_falling_back():
    # The owner chose Sendly and the secret is gone: mail must not quietly go out through Pawabase's account.
    mails = manager(sendly_key=PLATFORM_KEY)
    state = environment({"kind": "sendly", "api_key": "secret://GONE"})
    assert mails.provider(state) == "none"


def test_a_sendly_block_is_not_mistaken_for_an_smtp_provider():
    mails = manager()
    state = environment(
        {"kind": "sendly", "api_key": "secret://K", "host": "left-over.test"}, K=OWN_KEY
    )
    assert mails.provider(state) == "sendly"


# ── what goes out ────────────────────────────────────────────────────────


@pytest.fixture
def settings(settings):
    settings.sendly_key = PLATFORM_KEY
    settings.sendly_from = "Pawabase <no-reply@pawabase.test>"
    settings.sendly_webhook_secret = PLATFORM_SECRET
    return settings


@pytest.fixture
def sendly_calls(monkeypatch):
    """Sendly, replaced by a recording fake. Each call is ``(key, body)``."""
    calls = []

    def handler(request):
        body = json.loads(request.content) if request.content else None
        calls.append(
            (request.headers["authorization"].removeprefix("Bearer "), request.url.path, body)
        )
        if request.url.path == "/v1/domains":
            return httpx.Response(
                200, json={"data": [{"domain": "acme.test", "status": "verified"}]}
            )
        return httpx.Response(
            202,
            json={
                "id": f"sendly-{len(calls)}",
                "accepted": len(body["to"]),
                "skipped": 0,
                "status": "queued",
            },
        )

    monkeypatch.setattr(
        mail_module, "SendlyClient", partial(SendlyClient, transport=httpx.MockTransport(handler))
    )
    return calls


async def test_default_mail_goes_through_pawabases_sendly_as_pawabase(api, sendly_calls):
    state = await api.platform.state("development")
    sent = await api.platform.mail.send(
        state, ["ada@example.com"], "Welcome", text="Hi", from_email="Acme Support <help@acme.test>"
    )
    key, path, body = sendly_calls[-1]
    assert (key, path) == (PLATFORM_KEY, "/v1/messages")
    # Pawabase's account sends only from Pawabase's own verified address, with the app's name and the app's address as reply-to.
    assert body["from"] == "Acme Support <no-reply@pawabase.test>"
    assert body["replyTo"] == "help@acme.test"
    assert body["tracking"] is False
    row = await MailLog.get(id=sent["id"])
    assert row.status == "sent" and row.message_id == "sendly-1"
    assert row.provider_response["provider"] == "sendly"


async def test_mail_to_a_suppressed_address_is_logged_as_suppressed(api, monkeypatch):
    handler = lambda request: httpx.Response(202, json={"id": "m", "accepted": 0, "skipped": 1})  # noqa: E731
    monkeypatch.setattr(
        mail_module, "SendlyClient", partial(SendlyClient, transport=httpx.MockTransport(handler))
    )
    state = await api.platform.state("development")
    sent = await api.platform.mail.send(state, ["gone@example.com"], "Hi", text="x")
    assert sent["suppressed"] is True
    assert (await MailLog.get(id=sent["id"])).status == "suppressed"


async def test_a_refused_send_is_logged_as_failed_with_a_readable_reason(api, monkeypatch):
    handler = lambda request: httpx.Response(
        402, json={"code": "credits_exhausted", "message": "x"}
    )  # noqa: E731
    monkeypatch.setattr(
        mail_module, "SendlyClient", partial(SendlyClient, transport=httpx.MockTransport(handler))
    )
    state = await api.platform.state("development")
    with pytest.raises(RuntimeError, match="no credit left"):
        await api.platform.mail.send(state, ["a@example.com"], "Hi", text="x")
    row = await MailLog.filter(env="development").first()
    assert row.status == "failed" and "Buy credit" in row.error


async def test_the_connection_check_asks_sendly_about_a_key_without_sending(api, sendly_calls):
    out = await api.studio.post(
        f"{ENV}/mail/connection", json={"provider": "sendly", "api_key": OWN_KEY}
    )
    assert out == {
        "ok": True,
        "mode": "live",
        "domains": [{"domain": "acme.test", "verified": True}],
    }
    assert sendly_calls[-1][:2] == (OWN_KEY, "/v1/domains")
    assert all(call[1] != "/v1/messages" for call in sendly_calls)


async def test_the_smtp_connection_check_still_needs_a_host(api):
    from pawabase_server.core.clients import ServiceError

    with pytest.raises(ServiceError):
        await api.studio.post(f"{ENV}/mail/connection", json={"provider": "smtp"})


# ── what Sendly reports back ─────────────────────────────────────────────


def signed(body: dict, secret=PLATFORM_SECRET, when=None):
    raw = json.dumps(body).encode()
    stamp = str(int(when if when is not None else time.time()))
    digest = hmac.new(secret.encode(), f"{stamp}.".encode() + raw, hashlib.sha256).hexdigest()
    return raw, {
        "sendly-signature": digest,
        "sendly-timestamp": stamp,
        "content-type": "application/json",
    }


def event(kind, message_id, event_id, recipient="ada@example.com", detail=None):
    return {
        "id": event_id,
        "type": kind,
        "createdAt": "2026-12-05T10:00:00Z",
        "data": {
            "messageId": message_id,
            "recipient": recipient,
            "detail": detail,
            "occurredAt": "2026-12-05T10:00:01Z",
        },
    }


async def logged(sendly_message_id="m-1", status="sent", env="development"):
    return await MailLog.create(
        env=env,
        to=["ada@example.com"],
        subject="Hi",
        status=status,
        message_id=sendly_message_id,
        source="api",
    )


async def post(api, body, headers, path="/hooks/v1/sendly"):
    return await api.http.post(path, content=body, headers=headers)


async def test_a_delivered_event_marks_the_message_delivered(api):
    row = await logged()
    body, headers = signed(event("message.delivered", "m-1", "evt-1"))
    response = await post(api, body, headers)
    assert response.status_code == 200
    row = await MailLog.get(id=row.id)
    assert row.status == "delivered"
    assert row.provider_response["recipients"] == {"ada@example.com": "delivered"}


async def test_a_bounce_records_the_reason(api):
    row = await logged()
    body, headers = signed(event("message.bounced", "m-1", "evt-2", detail="mailbox full"))
    await post(api, body, headers)
    row = await MailLog.get(id=row.id)
    assert row.status == "bounced" and row.error == "mailbox full"


async def test_a_late_delivered_does_not_undo_a_bounce(api):
    row = await logged()
    for kind, event_id in (("message.bounced", "evt-a"), ("message.delivered", "evt-b")):
        body, headers = signed(event(kind, "m-1", event_id))
        await post(api, body, headers)
    assert (await MailLog.get(id=row.id)).status == "bounced"


async def test_the_same_event_twice_is_applied_once(api):
    row = await logged()
    body, headers = signed(event("message.opened", "m-1", "evt-open"))
    first = (await post(api, body, headers)).json()
    second = (await post(api, body, headers)).json()
    assert first["applied"] is True
    assert second == {"received": True, "applied": False, "reason": "already applied"}
    assert len((await MailLog.get(id=row.id)).provider_response["events"]) == 1


async def test_opening_a_message_keeps_its_status(api):
    row = await logged(status="delivered")
    body, headers = signed(event("message.opened", "m-1", "evt-3"))
    await post(api, body, headers)
    assert (await MailLog.get(id=row.id)).status == "delivered"


async def test_an_event_for_a_message_we_never_logged_is_acknowledged(api):
    body, headers = signed(event("message.delivered", "unknown", "evt-4"))
    response = await post(api, body, headers)
    assert response.status_code == 200 and response.json()["applied"] is False


async def test_a_forged_or_stale_delivery_is_refused_and_changes_nothing(api):
    row = await logged()
    body, headers = signed(event("message.bounced", "m-1", "evt-5"), secret="someone-elses")
    assert (await post(api, body, headers)).status_code == 401
    body, headers = signed(event("message.bounced", "m-1", "evt-6"), when=time.time() - 3600)
    assert (await post(api, body, headers)).status_code == 401
    assert (await post(api, b"{}", {})).status_code == 401
    assert (await MailLog.get(id=row.id)).status == "sent"


async def test_an_environment_with_its_own_sendly_account_uses_its_own_webhook_secret(api):
    row = await logged("m-own")
    other = await logged("m-other", env="production")
    state = await api.platform.state("development")
    state.environment.infra = {
        "mail": {"kind": "sendly", "api_key": OWN_KEY, "webhook_secret": "whsec-own"}
    }
    path = "/hooks/v1/development/sendly"
    body, headers = signed(event("message.delivered", "m-own", "evt-7"), secret="whsec-own")
    assert (await post(api, body, headers, path)).status_code == 200
    assert (await MailLog.get(id=row.id)).status == "delivered"
    # Pawabase's secret does not open an environment's own endpoint, and an environment cannot touch another's mail.
    body, headers = signed(event("message.delivered", "m-own", "evt-8"))
    assert (await post(api, body, headers, path)).status_code == 401
    body, headers = signed(event("message.bounced", "m-other", "evt-9"), secret="whsec-own")
    await post(api, body, headers, path)
    assert (await MailLog.get(id=other.id)).status == "sent"


async def test_the_platform_endpoint_is_off_until_a_secret_is_set(api):
    api.settings.sendly_webhook_secret = ""
    body, headers = signed(event("message.delivered", "m-1", "evt-10"))
    assert (await post(api, body, headers)).status_code == 404


# ── the Integrations tab ─────────────────────────────────────────────────


async def test_sendly_is_listed_under_integrations_and_becomes_installed_with_the_environments_own_key(
    api,
):
    def row(rows):
        return next(item for item in rows["data"] if item["key"] == "sendly")

    before = row(await api.studio.get(f"{ENV}/integrations"))
    assert before["name"] == "Sendly"
    assert (before["installed"], before["connected"], before["mode"]) == (False, False, None)
    state = await api.platform.state("development")
    state.environment.infra = {"mail": {"kind": "sendly", "api_key": OWN_KEY}}
    after = row(await api.studio.get(f"{ENV}/integrations"))
    assert (after["installed"], after["connected"], after["mode"]) == (True, True, "live")
