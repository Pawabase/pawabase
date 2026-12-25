"""The provider saved from Mail → Setup: masked when read, kept when the mask comes back, and the sender used without one."""

import json
from types import SimpleNamespace

from control.delivery.mail import service as mail_module
from control.delivery.mail.models import MailProvider
from control.delivery.mail.provider import MASK
from control.delivery.mail.service import MailManager
from control.delivery.state import State, box_of
from control.settings import Settings

ENV = "/platform/v1/envs/development"


async def test_a_saved_key_is_masked_and_survives_an_edit(api):
    block = {"host": "127.0.0.1", "port": 1, "username": "token-1", "password": "token-1", "from": "Acme <hi@acme.test>"}
    saved = (await api.studio.put(f"{ENV}/mail/provider", json=block))["provider"]
    assert saved["password"] == saved["username"] == MASK
    again = (await api.studio.put(f"{ENV}/mail/provider", json={**saved, "suppress": True}))["provider"]
    assert again["suppress"] is True and again["password"] == MASK
    config = await api.studio.get(f"{ENV}/mail/config")
    assert config["provider"] == "own" and "token-1" not in str(config)
    checked = await api.studio.post(f"{ENV}/mail/connection", json={"host": "127.0.0.1", "port": 1, "username": MASK})
    assert checked["ok"] is False
    await api.studio.delete(f"{ENV}/mail/provider")
    assert (await api.studio.get(f"{ENV}/mail/provider"))["provider"] == {}


async def test_a_sender_without_a_provider_names_pawabases_mail(monkeypatch):
    mails = MailManager(SimpleNamespace(settings=Settings(mail_host="smtp.test", mail_from="Pawabase <no-reply@pawabase.test>")))
    sent = {}

    async def nothing(*_):
        return None

    async def send_email(**message):
        sent.update(message)

    monkeypatch.setattr(mail_module, "consume", nothing)
    monkeypatch.setattr(mails, "client", lambda state: SimpleNamespace(send_email=send_email))
    state = State(mail={"from": "Acme <>", "reply_to": "help@acme.test"})
    await mails._deliver(state, to=["a@b.test"], subject="Hi", html=None, text="Hi")
    assert sent["from_email"] == "Acme <no-reply@pawabase.test>" and sent["reply_to"] == "help@acme.test"


async def test_a_change_made_by_another_process_is_seen_at_once(api):
    first = {"host": "127.0.0.1", "port": 1, "password": "first"}
    await api.studio.put(f"{ENV}/mail/provider", json=first)
    await api.studio.get(f"{ENV}/mail/provider")
    row = await MailProvider.first()
    row.sealed = box_of(api.control).seal(json.dumps({**first, "from": "Elsewhere <e@acme.test>"}))
    await row.save()
    assert (await api.studio.get(f"{ENV}/mail/provider"))["provider"]["from"] == "Elsewhere <e@acme.test>"
