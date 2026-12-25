"""Sign-in mail: who sends it, what it may send, what happens when a server refuses, and the project's own wording."""

import json
import socketserver
import threading
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from idhub.identity.emails.branding import clean_branding
from idhub.identity.emails.models import AuthMail
from idhub.identity.emails.senders import MASK
from idhub.identity.emails.service import clean

from ..support.harness import ADMIN

PLATFORM = {"x-idhub-admin": ADMIN}
CLOUD = {"kind": "sendly", "api_key": "sk_live_cloud", "from": "no-reply@pawabase.test"}


class Sendly:
    """Sendly's API, answering what a test asks for."""

    def __init__(self):
        self.calls, self.status = [], 202

    def __call__(self, request):
        self.calls.append((request.headers["authorization"], json.loads(request.content), request.headers["idempotency-key"]))
        return httpx.Response(self.status, json={"id": "m1", "accepted": 1} if self.status < 300 else {"message": "no"})


@pytest.fixture
def sendly(akz):
    api = Sendly()
    akz.idhub.mail.http = httpx.MockTransport(api)
    return api


class _Smtp(socketserver.StreamRequestHandler):
    def handle(self):
        def say(line):
            self.wfile.write(line.encode() + b"\r\n")

        say("220 test")
        while line := self.rfile.readline().decode().strip():
            verb = line.split(" ", 1)[0].upper()
            if verb == "EHLO":
                say("250 test")
            elif verb == "RCPT" and self.server.refuse:
                say("550 no such person")
            elif verb == "DATA":
                say("354 go on")
                body = b""
                while (part := self.rfile.readline()) != b".\r\n":
                    body += part
                self.server.got.append(body.decode())
                say("250 taken")
            elif verb == "QUIT":
                say("221 bye")
                return
            else:
                say("250 ok")


@pytest.fixture
def smtp():
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Smtp) as server:
        server.got, server.refuse = [], False
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield server
        server.shutdown()


async def cloud(akz, **body):
    reply = await akz.raw.put("/platform/v1/mail", json=body, headers=PLATFORM)
    assert reply.status_code == 200, reply.text
    return reply.json()


async def manage(akz, method, path="", **kwargs):
    return await akz.raw.request(method, f"/auth/v1/manage/mail{path}", headers=akz.service_headers(), **kwargs)


async def write(akz, to="ada@example.com"):
    await akz.idhub.mail.send(to=to, subject="Hi", text="A link", kind="magic", name="Acme")


async def test_a_sign_up_is_written_down_then_sent_with_clouds_credentials(akz, sendly):
    await cloud(akz, credentials=CLOUD)
    akz.api.auth["require_email_verification"] = True
    await akz.http.post("/auth/v1/signup", json={"email": "ada@example.com", "password": "correct-horse-1"}, headers=akz.headers())
    row = await AuthMail.get(kind="verify")
    assert row.status == "queued" and "http" not in row.sealed and not sendly.calls
    assert await akz.idhub.mail.send_due() == 1
    authorization, body, key = sendly.calls[0]
    assert authorization == "Bearer sk_live_cloud" and key == row.id
    assert body["from"] == "Acme <no-reply@pawabase.test>" and body["to"] == ["ada@example.com"] and body["tracking"] is False
    await row.refresh_from_db()
    assert (row.status, row.via, row.sealed) == ("sent", "pawabase", None)
    assert await akz.idhub.mail.send_due() == 0


async def test_only_the_platform_sets_clouds_credentials_and_limits(akz):
    reply = await akz.raw.put("/platform/v1/mail", json={"limits": {"per_month": 9}}, headers=akz.service_headers())
    assert reply.status_code == 403 and reply.json()["error"] == "platform_only"
    seen = await cloud(akz, credentials=CLOUD, limits={"per_hour": 3, "per_month": 9})
    assert seen["limits"] == {"per_hour": 3, "per_month": 9} and "sk_live" not in json.dumps(seen)
    assert "sk_live" not in (await manage(akz, "GET")).text
    # What is left out stays.
    assert (await cloud(akz, limits={"per_month": 5}))["via"] == "pawabase"
    assert (await cloud(akz, credentials=None))["via"] == "none"
    assert (await cloud(akz, credentials=CLOUD))["limits"] == {"per_hour": None, "per_month": 5}


async def test_the_limits_stop_clouds_credentials_but_not_the_projects_own(akz, sendly):
    await cloud(akz, credentials=CLOUD, limits={"per_hour": 1, "per_month": 5})
    for n in range(2):
        await write(akz, f"p{n}@example.com")
    await akz.idhub.mail.send_due()
    assert len(sendly.calls) == 1
    refused = await AuthMail.get(status="failed")
    assert "limit of 1 sign-in emails an hour" in refused.error
    await cloud(akz, limits={"per_month": 0})
    await write(akz)
    await akz.idhub.mail.send_due()
    assert len(sendly.calls) == 1
    own = {"kind": "sendly", "api_key": "sk_live_own", "from": "Shop <hi@shop.test>"}
    assert (await manage(akz, "PUT", json=own)).json()["limits"] is None
    await write(akz)
    await akz.idhub.mail.send_due()
    assert sendly.calls[-1][0] == "Bearer sk_live_own" and sendly.calls[-1][1]["from"] == "Shop <hi@shop.test>"


async def test_the_projects_own_key_is_masked_and_survives_an_edit(akz, sendly):
    own = {"kind": "sendly", "api_key": "sk_live_own", "from": "hi@shop.test"}
    saved = (await manage(akz, "PUT", json=own)).json()["own"]
    assert saved["api_key"] == MASK
    await manage(akz, "PUT", json={**saved, "from": "Shop <new@shop.test>"})
    assert (await manage(akz, "POST", "/test", json={"to": "me@shop.test"})).json() == {"ok": True, "error": None}
    assert sendly.calls[0][0] == "Bearer sk_live_own" and sendly.calls[0][1]["from"] == "Shop <new@shop.test>"
    assert (await manage(akz, "DELETE")).status_code == 204
    assert (await manage(akz, "GET")).json()["via"] == "none"


async def test_a_login_that_is_the_token_is_masked_too(akz):
    own = {"host": "smtp.postmarkapp.com", "username": "token-1", "password": "token-1", "from": "hi@shop.test"}
    assert "token-1" not in (await manage(akz, "PUT", json=own)).text


@pytest.mark.parametrize("bad", [{"from": "nobody"}, {"from": "a@b.test\nBcc: x@y.test"}, {"host": ""}, {"extra": 1}])
async def test_unusable_credentials_are_refused(akz, bad):
    reply = await manage(akz, "PUT", json={"host": "smtp.shop.test", "from": "hi@shop.test", **bad})
    assert reply.status_code == 422


async def test_smtp_sends_both_forms_and_a_refused_address_is_not_retried(akz, smtp):
    host, port = smtp.server_address
    await manage(akz, "PUT", json={"host": host, "port": port, "from": "hi@shop.test", "reply_to": "help@shop.test"})
    await akz.idhub.mail.send(to="ada@example.com", subject="Héllo", text="plain words", html="<p>rich words</p>", kind="magic", name="Acme")
    await akz.idhub.mail.send_due()
    (got,) = smtp.got
    assert "From: Acme <hi@shop.test>" in got and "Reply-To: help@shop.test" in got and "plain words" in got and "rich words" in got
    smtp.refuse = True
    await write(akz)
    await akz.idhub.mail.send_due()
    failed = await AuthMail.get(status="failed")
    assert failed.attempts == 1 and "no such person" in failed.error


async def test_a_login_is_not_sent_without_encryption(akz, smtp):
    host, port = smtp.server_address
    await manage(akz, "PUT", json={"host": host, "port": port, "username": "u", "password": "p", "from": "hi@shop.test"})
    tested = (await manage(akz, "POST", "/test", json={"to": "me@shop.test"})).json()
    assert tested["ok"] is False and "no encryption" in tested["error"]


async def test_a_server_in_trouble_is_tried_again_and_counted_once(akz, sendly):
    await cloud(akz, credentials=CLOUD, limits={"per_hour": 10})
    sendly.status = 503
    await write(akz)
    for attempt in range(1, 6):
        assert await akz.idhub.mail.send_due() == 1
        row = await AuthMail.get(kind="magic")
        assert row.attempts == attempt and await akz.idhub.mail.send_due() == 0
        await AuthMail.filter(status="queued").update(due_at=datetime.now(UTC) - timedelta(seconds=1))
    assert row.status == "failed" and row.sealed is None
    assert (await manage(akz, "GET")).json()["used"] == {"per_hour": 1, "per_month": 1}


async def test_cloud_sends_with_the_projects_key_until_it_has_a_provider_of_its_own(akz):
    calls, answer = [], [httpx.Response(200, json={"sent": True})]

    def reply(request):
        calls.append(request)
        return answer[0]

    akz.idhub.mail.http = httpx.MockTransport(reply)
    akz.idhub.mail.senders.settings.control_key = "project-key"
    through = {"kind": "cloud", "url": "https://cloud.test/hooks/v1/cloud/project-mail", "from": "no-reply@pawabase.test"}
    assert (await manage(akz, "PUT", json=through)).status_code == 422  # an owner may not say where the project's key goes
    seen = await cloud(akz, credentials=through, limits={"per_hour": 10})
    assert (seen["via"], seen["from"]) == ("pawabase", "no-reply@pawabase.test")
    await write(akz)
    await akz.idhub.mail.send_due()
    row, body = await AuthMail.get(status="sent"), json.loads(calls[0].content)
    assert str(calls[0].url) == through["url"] and calls[0].headers["authorization"] == "Bearer project-key"
    assert body == {"to": "ada@example.com", "name": "Acme", "subject": "Hi", "text": "A link", "html": None, "key": row.id}

    answer[0] = httpx.Response(429, json={"error": "limit_reached", "message": "The limit is reached."})
    await write(akz)
    await akz.idhub.mail.send_due()
    assert (await AuthMail.get(status="failed")).error == "The limit is reached."
    answer[0] = httpx.Response(502, text="bad gateway")
    await write(akz)
    await akz.idhub.mail.send_due()
    assert (await AuthMail.get(status="queued")).attempts == 1  # Cloud is away: tried again

    asked = len(calls)
    await manage(akz, "PUT", json={"kind": "sendly", "api_key": "sk_live_own", "from": "hi@shop.test"})
    answer[0] = httpx.Response(202, json={"accepted": 1})
    await write(akz)
    await akz.idhub.mail.send_due()
    assert calls[asked].headers["authorization"] == "Bearer sk_live_own" and calls[asked].url.host == "api.sendlyai.com"


async def test_with_no_credentials_the_sign_in_goes_on_and_the_log_says_why(akz):
    await akz.signup()
    await write(akz)
    await akz.idhub.mail.send_due()
    log = (await manage(akz, "GET", "/log?status=failed&q=ADA")).json()
    assert log["data"][0]["error"].startswith("Nothing to send with") and "sealed" not in log["data"][0]


def test_wording_must_keep_its_link_and_its_braces():
    assert clean({"verify": {"subject": "Hi {project}", "text": "Go {link}", "template": "old"}, "magic": {"template": "old"}}) == {
        "verify": {"subject": "Hi {project}", "text": "Go {link}"}
    }
    for bad in ({"verify": {"text": "no way in"}}, {"verify": {"subject": "a { b"}}, {"verify": {"subject": "{project.__class__}"}}, {"other": {}}):
        with pytest.raises(ValueError):
            clean(bad)


async def test_the_projects_wording_is_sent(akz):
    akz.api.auth["emails"] = {"recovery": {"subject": "Back into {project}", "text": "Here:\n\n{link}"}}
    await akz.signup()
    await akz.http.post("/auth/v1/recover", json={"email": "ada@example.com"}, headers=akz.headers())
    sent = akz.idhub.mail.last("ada@example.com")
    assert sent["subject"] == "Back into Acme" and sent["text"].startswith("Here:\n\nhttp")


def test_logo_and_bucket_are_removed_from_branding():
    kept = clean_branding({"logo_url": "https://cdn.test/l.png", "logo_bucket": "brand", "primary": "#ff7049"})
    assert kept == {"primary": "#ff7049"}
