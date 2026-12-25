"""What the rest of the instance gets from Mail, and Mail when the rest of the instance is not there."""

from datetime import UTC, datetime, timedelta

from mail.models import MailLog

ENV = "/mail/v1/manage"
INTERNAL = "/internal/v1/mail"


async def test_the_internal_routes_and_templates_need_a_secret_key(api):
    await api.studio.post(f"{ENV}/mail-templates", json={"name": "welcome", "subject": "Hi", "html": "<p>Hi</p>"})
    for headers in ({}, api.idhub.headers(), api.idhub.headers(user="ada")):
        for path in (f"{INTERNAL}/summary", f"{INTERNAL}/messages", "/mail/v1/templates/welcome"):
            assert (await api.http.get(path, headers=headers)).status_code in (401, 403), path
        assert (await api.http.post(f"{INTERNAL}/erase", headers=headers, json={"email": "a@b.test"})).status_code in (401, 403)
    assert (await api.studio.get("/mail/v1/templates/welcome"))["subject"] == "Hi"


async def test_counts_and_messages_for_control(api):
    now = datetime.now(UTC)
    old = await MailLog.create(to=["old@b.test"], subject="Old", status="sent")
    await MailLog.filter(id=old.id).update(created_at=now - timedelta(days=3))
    await MailLog.create(to=["a@b.test"], subject="One", status="failed", error="Connection refused", html="<p>private</p>")
    await MailLog.create(to=["b@b.test"], subject="Two", status="queued")
    since = (now - timedelta(hours=1)).isoformat()
    found = await api.studio.get(f"{INTERNAL}/summary", params={"since": since})
    assert (found["total"], found["by_status"], found["waiting"]) == (2, {"failed": 1, "queued": 1}, 1) and found["oldest_waiting"]
    listed = await api.studio.get(f"{INTERNAL}/messages", params={"since": since, "status": "failed,bounced", "q": "refused"})
    assert listed["total"] == 1 and listed["data"][0]["subject"] == "One" and "private" not in str(listed)
    one = await api.studio.get(f"{INTERNAL}/messages/{listed['data'][0]['id']}")
    assert one["error"] == "Connection refused" and "html" not in one


async def test_a_person_is_forgotten(api):
    await MailLog.create(to=["ada@b.test"], subject="Hi", status="sent", text="Hello Ada")
    assert await api.studio.post(f"{INTERNAL}/erase", json={"email": "ada@b.test"}) == {"emails": 1}
    assert "ada" not in str(await MailLog.all().values()).lower()


async def test_mail_works_with_every_other_service_down(api):
    api.others.down |= {"control", "flowrun", "idhub"}
    await api.studio.put(f"{ENV}/mail/provider", json={"host": "127.0.0.1", "port": 1, "suppress": True})
    sent = await api.studio.post("/mail/v1/send", json={"to": "a@b.test", "subject": "Hi", "text": "Hi"})
    await api.mail.send_due()
    assert (await MailLog.get(id=sent["id"])).status in ("sent", "suppressed")
    await api.studio.post(f"{ENV}/mail-templates", json={"name": "welcome", "subject": "Hi", "html": "<p>Hi</p>"})
    assert await api.studio.get(f"{ENV}/mail/insights")
