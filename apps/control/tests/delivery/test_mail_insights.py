"""What Analytics says about mail, and finding a message in the log."""

from datetime import UTC, datetime, timedelta

import pytest

from control.delivery.mail.insights import reason_of
from control.delivery.mail.models import MailLog

ENV = "/platform/v1/envs/development"


async def _log(status, to="ada@example.com", **fields):
    return await MailLog.create(to=[to] if isinstance(to, str) else to, subject=fields.pop("subject", "Hi"), status=status, **fields)


async def _read(api, minutes=60):
    return await api.studio.get(f"{ENV}/mail/insights", params={"minutes": minutes})


async def test_every_outcome_is_counted_once(api):
    for status in ("sent", "delivered", "bounced", "complained", "failed", "suppressed", "queued", "canceled"):
        await _log(status)
    found = await _read(api)
    counts = found["totals"]
    assert counts["total"] == 8 and counts["out"] == 4
    assert [counts[k] for k in ("delivered", "bounced", "complained", "failed", "held", "waiting")] == [2, 1, 1, 1, 1, 1]
    assert found["previous"]["total"] == 0
    assert sum(p["arrived"] for p in found["series"]) == 2 and sum(p["problems"] for p in found["series"]) == 3
    assert sum(h["n"] for h in found["hours"]) == 4


async def test_opens_and_clicks_come_from_what_the_provider_reported(api):
    await _log("delivered", template="receipt", provider_response={"events": [{"id": "1", "type": "message.opened"}]})
    await _log("delivered", template="receipt", provider_response={"events": [{"id": "2", "type": "message.clicked"}]})
    await _log("delivered", source="flow")
    found = await _read(api)
    assert found["totals"]["opened"] == 2 and found["totals"]["clicked"] == 1
    assert [(t["name"], t["total"], t["opened"]) for t in found["templates"]] == [("receipt", 2, 2), ("", 1, 0)]
    assert {s["name"] for s in found["sources"]} == {"api", "flow"}


async def test_domains_reasons_and_addresses(api):
    await _log("sent", ["a@one.com", "b@one.com", "c@two.com"])
    await _log("bounced", "gone@two.com", error="550 5.1.1 no such user")
    await _log("failed", "gone@two.com", error="550 5.1.1 no such user")
    await _log("bounced", ["ok@one.com", "bad@one.com"], error="mailbox full", provider_response={"recipients": {"bad@one.com": "bounced"}})
    found = await _read(api)
    assert found["domains"] == [{"name": "two.com", "total": 3, "problems": 2}, {"name": "one.com", "total": 2, "problems": 1}]
    assert [(r["reason"], r["n"]) for r in found["reasons"]] == [("unknown", 2), ("full", 1)]
    assert [(a["address"], a["n"], a["reason"]) for a in found["addresses"]] == [("gone@two.com", 2, "unknown"), ("bad@one.com", 1, "full")]


async def test_how_long_mail_waited(api):
    now = datetime.now(UTC)
    await _log("sent", sent_at=now + timedelta(seconds=1))
    await _log("sent", sent_at=now + timedelta(seconds=30))
    await _log("sent", sent_at=now + timedelta(minutes=30), scheduled_at=now)  # it was asked to wait
    speed = (await _read(api))["speed"]
    assert speed["total"] == 2 and speed["under_2"] == 1 and speed["under_10"] == 1 and speed["under_60"] == 2


async def test_a_period_leaves_older_mail_out(api):
    row = await _log("sent")
    await MailLog.filter(id=row.id).update(created_at=datetime.now(UTC) - timedelta(minutes=90))
    found = await _read(api)
    assert found["totals"]["total"] == 0 and found["previous"]["total"] == 1


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        ("QuotaExceeded: This project's plan allows 100 emails this month; it has 100.", "allowance"),
        ("SMTPAuthenticationError: (535, b'Authentication failed')", "login"),
        ("the domain is not verified", "sender"),
        ("552 mailbox full", "full"),
        ("550 5.1.1 user unknown", "unknown"),
        ("554 5.7.1 message looks like spam", "spam"),
        ("429 Too Many Requests", "rate"),
        ("ConnectError: could not reach the server", "unreachable"),
        ("something else", "other"),
        (None, "other"),
    ],
)
def test_reasons_in_the_words_of_mail_servers(error, reason):
    assert reason_of("failed", error) == reason


async def test_the_log_is_searched_and_filtered(api):
    await _log("sent", "ada@example.com", subject="Your 100% receipt", source="flow")
    await _log("bounced", "bob@example.com", template="welcome")
    await _log("complained", "eve@example.com")

    async def found(**params):
        return [m["to"][0] for m in (await api.studio.get(f"{ENV}/mail/log", params=params))["data"]]

    assert await found(status="bounced,complained") == ["eve@example.com", "bob@example.com"]
    assert await found(q="BOB@") == ["bob@example.com"]
    assert await found(q="100%") == ["ada@example.com"] and await found(q="1_0") == []
    assert await found(source="flow") == ["ada@example.com"]
    assert await found(template="welcome", minutes=60) == ["bob@example.com"]
    page = await api.studio.get(f"{ENV}/mail/log", params={"limit": 2})
    assert len(page["data"]) == 2 and page["more"] is True
