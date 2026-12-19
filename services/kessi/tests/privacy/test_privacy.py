"""Privacy requests: export what is held about a person, or erase them, and keep a record that holds no personal data."""

import hashlib

import pytest

from kessi.identity.accounts.models import LoginEvent
from kessi.identity.accounts.models import User as AuthUser
from tests.support.compat import ServiceError

BASE = "/admin/v1/envs/development"


async def _person(akz, email="privacy@example.com"):
    made = await akz.admin.post(
        f"{BASE}/users", json={"email": email, "password": "correct-horse-1"}
    )
    await akz.http.post(
        "/auth/v1/token",
        json={"grant_type": "password", "email": email, "password": "correct-horse-1"},
        headers=akz.headers(),
    )
    return made["id"]


def _request(akz, user_id, path="/rest/v1/notes"):
    akz.nesto.requests.append(dict(
        request_id=f"r-{path}",
        service="gateway",
        env="development",
        method="GET",
        path=path,
        status=200,
        duration_ms=5,
        started_at="2026-10-30T10:00:00+00:00",
        user=str(user_id),
        ip="10.1.1.1",
        country="NG",
        user_agent="curl/8",
        notes={
            "http": {
                "request_headers": [["x-forwarded-for", "10.1.1.1"], ["user-agent", "curl/8"]]
            },
            "spans": [],
        },
    ))


async def test_an_export_gathers_what_is_held_and_never_a_secret(akz):
    user_id = await _person(akz)
    _request(akz, user_id)

    answer = await akz.admin.post(f"{BASE}/users/{user_id}/privacy/export")
    data = answer["data"]

    assert data["profile"]["email"] == "privacy@example.com"
    assert data["sign_in_history"] and data["sign_in_history"][0]["kind"] == "sign_in"
    assert data["requests"] == {
        "total": 1,
        "listed": 1,
        "items": [
            {
                "method": "GET",
                "path": "/rest/v1/notes",
                "status": 200,
                "duration_ms": 5.0,
                "ip": "10.1.1.1",
                "country": "NG",
                "user_agent": "curl/8",
                "at": "2026-10-30T10:00:00+00:00",
            }
        ],
    }
    assert "not_included" in data

    def keys(value):
        if isinstance(value, dict):
            for key, inner in value.items():
                yield key
                yield from keys(inner)
        elif isinstance(value, list):
            for inner in value:
                yield from keys(inner)

    secretive = (
        "hash",
        "secret",
        "ciphertext",
        "public_key",
        "credential",
        "token",
        "password_hash",
    )
    assert not [key for key in keys(data) if any(word in key.lower() for word in secretive)]
    assert answer["request"]["kind"] == "export" and answer["request"]["result"]["requests"] == 1


async def test_erasing_needs_the_email_typed_out(akz):
    user_id = await _person(akz)
    with pytest.raises(ServiceError):
        await akz.admin.post(
            f"{BASE}/users/{user_id}/privacy/erase", json={"confirm": "someone@else.com"}
        )
    assert await AuthUser.filter(id=user_id, deleted_at=None).exists()


async def test_erasing_clears_everything_that_pointed_to_the_person(akz):
    user_id = await _person(akz)
    _request(akz, user_id)
    sent = akz.nesto.mail(
        env="development",
        to=["Privacy <privacy@example.com>", "team@example.com"],
        subject="Your order",
        status="sent",
        html="<p>Hello Privacy, your address is 1 Main St</p>",
        text="Hello Privacy",
        data={"name": "Privacy"},
    )

    answer = await akz.admin.post(
        f"{BASE}/users/{user_id}/privacy/erase", json={"confirm": "Privacy@Example.com"}
    )
    result = answer["request"]["result"]
    assert result["emails"] == 1
    sent = next(m for m in akz.nesto.mails if m["id"] == sent["id"])
    assert sent["to"] == ["team@example.com"] and (sent["html"], sent["text"], sent["data"]) == (None,) * 3
    assert sent["subject"] == "Your order" and sent["status"] == "sent"

    assert result["requests"] == 1 and result["sign_in_records"] >= 1
    user = await AuthUser.get(id=user_id)
    assert user.deleted_at is not None and user.email.endswith("@pawabase.invalid")
    assert (user.name, user.avatar_url, user.phone, user.user_metadata, user.last_sign_in_ip) == (
        "",
        None,
        None,
        {},
        None,
    )
    assert not await LoginEvent.filter(user_id=user_id).exists()
    assert not await LoginEvent.filter(email="privacy@example.com").exists()
    scrubbed = next(r for r in akz.nesto.requests if r["request_id"] == "r-/rest/v1/notes")
    assert (scrubbed["user"], scrubbed["ip"], scrubbed["country"], scrubbed["user_agent"]) == (
        None,
        None,
        None,
        None,
    )
    assert scrubbed["path"] == "/rest/v1/notes"  # what happened stays, who it was does not
    assert (
        "http" not in scrubbed["notes"] and scrubbed["notes"].get("spans") == []
    )  # the headers (an address, a browser) go too
    signed = await akz.http.post(
        "/auth/v1/token",
        json={
            "grant_type": "password",
            "email": "privacy@example.com",
            "password": "correct-horse-1",
        },
        headers=akz.headers(),
    )
    assert signed.status_code >= 400


async def test_the_record_of_a_request_holds_no_address(akz):
    user_id = await _person(akz, "record@example.com")
    await akz.admin.post(f"{BASE}/users/{user_id}/privacy/export")
    await akz.admin.post(
        f"{BASE}/users/{user_id}/privacy/erase", json={"confirm": "record@example.com"}
    )

    listed = (await akz.admin.get(f"{BASE}/privacy/requests"))["data"]

    assert [row["kind"] for row in listed] == ["erase", "export"]
    assert all(row["subject_id"] == user_id for row in listed)
    assert all(
        row["subject_hash"] == hashlib.sha256(b"record@example.com").hexdigest() for row in listed
    )
    assert "record@example.com" not in str(listed)
