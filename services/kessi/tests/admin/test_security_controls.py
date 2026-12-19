"""Per-environment sign-up restrictions, lockout, session limits, and env-wide session and invitation admin."""

import pytest

from tests.support.compat import ServiceError

BASE = "/admin/v1/envs/development"


async def _signup(akz, email):
    return await akz.http.post(
        "/auth/v1/signup",
        json={"email": email, "password": "correct-horse-1"},
        headers=akz.headers(),
    )


async def _sign_in(akz, email, password="correct-horse-1"):
    return await akz.http.post(
        "/auth/v1/token",
        json={"grant_type": "password", "email": email, "password": password},
        headers=akz.headers(),
    )


async def test_sign_ups_can_be_limited_by_email_domain(akz):
    akz.api.auth = {
        "allowed_email_domains": ["acme.com"],
        "blocked_email_domains": ["spam.acme.com"],
    }
    assert (await _signup(akz, "ada@example.com")).status_code == 403
    assert (await _signup(akz, "ada@spam.acme.com")).status_code == 403
    assert (await _signup(akz, "ada@acme.com")).status_code == 201
    # An operator can still create anyone.
    made = await akz.admin.post(
        f"{BASE}/users", json={"email": "bob@example.com", "password": "correct-horse-1"}
    )
    assert made["email"] == "bob@example.com"


async def test_lockout_follows_the_environment_setting(akz):
    akz.api.auth = {"lockout_threshold": 2, "lockout_minutes": 5}
    await akz.signup("ada@example.com")
    for _ in range(2):
        assert (await _sign_in(akz, "ada@example.com", "wrong-password-1")).status_code == 400
    assert (await _sign_in(akz, "ada@example.com")).status_code == 429
    locked = await akz.admin.get(f"{BASE}/users", params={"status": "locked"})
    assert [u["email"] for u in locked["data"]] == ["ada@example.com"]
    user_id = locked["data"][0]["id"]
    await akz.admin.patch(f"{BASE}/users/{user_id}", json={"unlock": True})
    assert (await _sign_in(akz, "ada@example.com")).status_code == 200


async def test_the_oldest_session_ends_over_the_limit(akz):
    akz.api.auth = {"max_sessions": 2}
    await akz.signup("ada@example.com")
    assert (await _sign_in(akz, "ada@example.com")).status_code == 200
    assert (await _sign_in(akz, "ada@example.com")).status_code == 200
    sessions = (await akz.admin.get(f"{BASE}/sessions"))["data"]
    assert len(sessions) == 2 and {s["email"] for s in sessions} == {"ada@example.com"}
    await akz.admin.delete(f"{BASE}/sessions/{sessions[0]['id']}")
    assert len((await akz.admin.get(f"{BASE}/sessions"))["data"]) == 1
    with pytest.raises(ServiceError) as gone:
        await akz.admin.delete(f"{BASE}/sessions/{sessions[0]['id']}")
    assert gone.value.status == 404


async def test_pending_invitations_are_listed_and_can_be_revoked(akz):
    owner = await akz.signup("ada@example.com")
    headers = akz.headers(token=owner["access_token"])
    await akz.http.post("/auth/v1/orgs", json={"slug": "acme-inc", "name": "Acme"}, headers=headers)
    sent = await akz.http.post(
        "/auth/v1/orgs/acme-inc/invitations",
        json={"email": "bob@example.com", "role": "member"},
        headers=headers,
    )
    assert sent.status_code == 201
    pending = (await akz.admin.get(f"{BASE}/invitations"))["data"]
    assert [(i["email"], i["org"]) for i in pending] == [("bob@example.com", "acme-inc")]
    await akz.admin.delete(f"{BASE}/invitations/{pending[0]['id']}")
    assert (await akz.admin.get(f"{BASE}/invitations"))["data"] == []


async def test_an_operator_invites_and_resends(akz):
    from tests.support.compat import ServiceError

    ada = await akz.signup("ada@example.com")
    await akz.http.post(
        "/auth/v1/orgs",
        json={"slug": "acme-inc", "name": "Acme"},
        headers=akz.headers(token=ada["access_token"]),
    )
    sent = await akz.admin.post(
        f"{BASE}/orgs/acme-inc/invitations", json={"email": "bob@example.com", "role": "admin"}
    )
    assert sent["email"] == "bob@example.com" and sent["role"] == "admin"
    first = akz.api.last_token()
    with pytest.raises(ServiceError) as already:
        await akz.admin.post(f"{BASE}/orgs/acme-inc/invitations", json={"email": "ada@example.com"})
    assert already.value.status == 409
    with pytest.raises(ServiceError) as bad:
        await akz.admin.post(
            f"{BASE}/orgs/acme-inc/invitations", json={"email": "bob@example.com", "role": "king"}
        )
    assert bad.value.status == 422

    await akz.admin.post(f"{BASE}/invitations/{sent['id']}/resend", json={})
    second = akz.api.last_token()
    assert second != first
    bob = await akz.signup("bob@example.com")
    headers = akz.headers(token=bob["access_token"])
    old = await akz.http.post("/auth/v1/invitations/accept", json={"token": first}, headers=headers)
    assert old.status_code == 400
    new = await akz.http.post(
        "/auth/v1/invitations/accept", json={"token": second}, headers=headers
    )
    assert new.status_code == 200 and new.json()["role"] == "admin"


async def test_a_users_activity_covers_sign_ins_account_edits_and_requests(akz):
    from datetime import UTC, datetime, timedelta

    from kessi.identity.accounts.models import LoginEvent

    made = await akz.admin.post(
        f"{BASE}/users", json={"email": "grid@example.com", "password": "correct-horse-1"}
    )
    user_id = made["id"]
    now = datetime.now(UTC)

    async def request(days_ago, status, who=user_id, path="/rest/v1/notes"):
        akz.nesto.requests.append(dict(
            id=len(akz.nesto.requests) + 1,
            request_id=f"r{days_ago}{status}{who}{path}",
            service="gateway",
            env="development",
            method="GET",
            path=path,
            route=path,
            status=status,
            duration_ms=12,
            started_at=(now - timedelta(days=days_ago)).isoformat(),
            user=str(who),
        ))

    for days_ago, status in [(0, 200), (0, 500), (3, 200), (400, 200)]:
        await request(days_ago, status)
    await request(0, 200, path="/rest/v1/orders")
    await request(0, 200, who="someone-else")
    for kind, success in [
        ("sign_in", True),
        ("sign_in", False),
        ("profile_updated", True),
        ("password_changed", True),
        ("refresh", True),
    ]:
        await LoginEvent.create(
            env="development", user_id=user_id, kind=kind, success=success, ip="10.0.0.1"
        )

    answer = await akz.admin.get(f"{BASE}/users/{user_id}/activity")

    # 4 requests in the window (the old one and the other person's are out), 2 sign-ins, 2 account edits; the token refresh is not counted
    assert answer["by_type"] == {"signin": 2, "account": 2, "request": 4}
    assert answer["total"] == 8
    today = answer["days"][now.date().isoformat()]
    assert (
        today["request"] == 3
        and today["signin"] == 2
        and today["account"] == 2
        and today["failed"] == 2
    )
    assert answer["summary"]["failed"] == 2 and answer["summary"]["addresses"] == 1
    assert answer["summary"]["top_routes"][0] == {"route": "GET /rest/v1/notes", "count": 3}
    assert (await akz.admin.get(f"{BASE}/users/{user_id}/activity?weeks=1"))["total"] == 8

    feed = await akz.admin.get(f"{BASE}/users/{user_id}/timeline?limit=50")
    titles = [row["title"] for row in feed["data"]]
    assert (
        "Edited their profile" in titles
        and "Changed their password" in titles
        and "Failed: signed in" in titles
    )
    assert "GET /rest/v1/orders" in titles and not any(
        "refresh" in title.lower() for title in titles
    )
    assert [row["at"] for row in feed["data"]] == sorted(
        (row["at"] for row in feed["data"]), reverse=True
    )
    only = await akz.admin.get(f"{BASE}/users/{user_id}/timeline?type=account")
    assert {row["type"] for row in only["data"]} == {"account"}
    page = await akz.admin.get(f"{BASE}/users/{user_id}/timeline?limit=3")
    assert len(page["data"]) == 3 and page["next_before"]
    older = await akz.admin.get(
        f"{BASE}/users/{user_id}/timeline?limit=50&before={page['next_before']}"
    )
    assert not {row["id"] for row in older["data"]} & {row["id"] for row in page["data"]}


async def test_editing_your_own_account_leaves_a_record(akz):
    await akz.http.post(
        "/auth/v1/signup",
        json={"email": "edit@example.com", "password": "correct-horse-1"},
        headers=akz.headers(),
    )
    signed = await akz.http.post(
        "/auth/v1/token",
        json={"grant_type": "password", "email": "edit@example.com", "password": "correct-horse-1"},
        headers=akz.headers(),
    )
    token = signed.json()["access_token"]
    edit = await akz.http.patch(
        "/auth/v1/user",
        json={"name": "Edi Tor"},
        headers={**akz.headers(), "Authorization": f"Bearer {token}"},
    )
    assert edit.status_code == 200
    users = await akz.admin.get(f"{BASE}/users?search=edit@example.com")
    user_id = users["data"][0]["id"]
    feed = await akz.admin.get(f"{BASE}/users/{user_id}/timeline?type=account")
    assert [(row["kind"], row["detail"]) for row in feed["data"]] == [("profile_updated", "name")]
