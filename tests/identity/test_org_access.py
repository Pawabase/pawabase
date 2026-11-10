"""Organizations with roles of their own: permissions, the catalog, teams that grant roles, domains, seats, security, activity."""

import pytest

from pawabase_server.core.clients import ServiceError
from pawabase_server.core.tokens import peek_claims
from pawabase_server.identity import org_access
from pawabase_server.policies.engine import PolicyEngine

ADMIN = "/admin/v1/envs/development"
PASSWORD = "correct-horse-1"


async def _person(akz, email):
    return await akz.admin.post(f"{ADMIN}/users", json={"email": email, "password": PASSWORD})


async def _sign_in(akz, email, org=None):
    body = {"grant_type": "password", "email": email, "password": PASSWORD}
    if org:
        body["org"] = org
    return await akz.http.post("/auth/v1/token", json=body, headers=akz.headers())


async def _headers(akz, email, org=None):
    response = await _sign_in(akz, email, org)
    assert response.status_code == 200, response.text
    return akz.headers(token=response.json()["access_token"])


async def _org_with(akz, *members):
    """acme, owned by ada@acme.test, with each (email, role) added."""
    await _person(akz, "ada@acme.test")
    await akz.admin.post(
        f"{ADMIN}/orgs", json={"slug": "acme", "name": "Acme", "owner_email": "ada@acme.test"}
    )
    ids = {}
    for email, role in members:
        person = await _person(akz, email)
        ids[email] = person["id"]
        await akz.admin.post(f"{ADMIN}/orgs/acme/members", json={"email": email, "role": role})
    return ids


async def test_an_organization_defines_its_own_role_and_tokens_carry_its_permissions(akz):
    # The application declares its permissions by defining a role every organization has.
    billing = await akz.admin.put(
        f"{ADMIN}/org-roles/billing",
        json={"name": "Billing", "permissions": ["invoices.read", "invoices.write"]},
    )
    assert billing["source"] == "environment"
    catalog = {p["key"] for p in (await akz.admin.get(f"{ADMIN}/org-permissions"))["data"]}
    assert {"invoices.read", "invoices.write", "org:members.invite"} <= catalog

    ids = await _org_with(akz, ("bob@acme.test", "member"))
    ada = await _headers(akz, "ada@acme.test")

    # The owner makes a role only Acme has, from the catalog.
    made = await akz.http.put(
        "/auth/v1/orgs/acme/roles/support",
        json={"name": "Support", "permissions": ["invoices.read", "org:members.invite"]},
        headers=ada,
    )
    assert made.status_code == 201, made.text
    assert made.json()["source"] == "organization"
    unknown = await akz.http.put(
        "/auth/v1/orgs/acme/roles/odd",
        json={"name": "Odd", "permissions": ["rockets.launch"]},
        headers=ada,
    )
    assert unknown.status_code == 422
    shadow = await akz.http.put(
        "/auth/v1/orgs/acme/roles/billing", json={"name": "Mine"}, headers=ada
    )
    assert shadow.status_code == 409

    bob_id = ids["bob@acme.test"]
    moved = await akz.http.put(
        f"/auth/v1/orgs/acme/members/{bob_id}", json={"role": "support"}, headers=ada
    )
    assert moved.status_code == 200, moved.text

    signed_in = await _sign_in(akz, "bob@acme.test", org="acme")
    claims = peek_claims(signed_in.json()["access_token"])
    assert claims["org"] == "acme" and claims["org_role"] == "support"
    assert claims["org_perms"] == ["invoices.read", "org:members.invite"]
    assert claims["org_id"]
    assert signed_in.json()["org_permissions"] == ["invoices.read", "org:members.invite"]

    # Support may invite, but not change roles, and not hand out a role it does not hold.
    bob = akz.headers(token=signed_in.json()["access_token"])
    invited = await akz.http.post(
        "/auth/v1/orgs/acme/invitations",
        json={"email": "cy@acme.test", "role": "viewer"},
        headers=bob,
    )
    assert invited.status_code == 201, invited.text
    too_much = await akz.http.post(
        "/auth/v1/orgs/acme/invitations",
        json={"email": "di@acme.test", "role": "billing"},
        headers=bob,
    )
    assert too_much.status_code == 403
    no_manage = await akz.http.put(
        f"/auth/v1/orgs/acme/members/{bob_id}", json={"role": "admin"}, headers=bob
    )
    assert no_manage.status_code == 403
    assert no_manage.json()["permission"] == "org:members.manage"

    # The role cannot go while someone has it.
    assert (
        await akz.http.delete("/auth/v1/orgs/acme/roles/support", headers=ada)
    ).status_code == 409


async def test_a_manager_cannot_grant_more_than_they_hold(akz):
    await akz.admin.put(
        f"{ADMIN}/org-roles/billing", json={"name": "Billing", "permissions": ["invoices.write"]}
    )
    ids = await _org_with(akz, ("bob@acme.test", "admin"), ("cy@acme.test", "member"))
    bob = await _headers(akz, "bob@acme.test")
    # Admins hold every org: permission except deleting, and no application permissions by default.
    assert (
        await akz.http.put(
            "/auth/v1/orgs/acme/roles/deleter",
            json={"name": "Deleter", "permissions": ["org:delete"]},
            headers=bob,
        )
    ).status_code == 403
    assert (
        await akz.http.put(
            f"/auth/v1/orgs/acme/members/{ids['cy@acme.test']}",
            json={"role": "billing"},
            headers=bob,
        )
    ).status_code == 403
    assert (
        await akz.http.put(
            f"/auth/v1/orgs/acme/members/{ids['cy@acme.test']}", json={"role": "owner"}, headers=bob
        )
    ).status_code == 403
    # Admins cannot remove an owner.
    ada_id = (await akz.admin.get(f"{ADMIN}/orgs/acme"))["members"][0]["user_id"]
    assert (
        await akz.http.delete(f"/auth/v1/orgs/acme/members/{ada_id}", headers=bob)
    ).status_code == 403


async def test_the_environment_changes_a_built_in_role_and_teams_add_permissions(akz):
    await akz.admin.put(
        f"{ADMIN}/org-roles/member", json={"name": "Member", "permissions": ["projects.*"]}
    )
    await akz.admin.put(
        f"{ADMIN}/org-permissions/projects.read", json={"description": "See projects"}
    )
    await akz.admin.put(
        f"{ADMIN}/org-roles/billing", json={"name": "Billing", "permissions": ["invoices.write"]}
    )
    ids = await _org_with(akz, ("bob@acme.test", "member"))
    ada = await _headers(akz, "ada@acme.test")

    team = await akz.http.post(
        "/auth/v1/orgs/acme/teams",
        json={"slug": "finance", "name": "Finance", "role": "billing"},
        headers=ada,
    )
    assert team.status_code == 201, team.text
    await akz.http.put(
        f"/auth/v1/orgs/acme/teams/finance/members/{ids['bob@acme.test']}", headers=ada
    )

    claims = peek_claims((await _sign_in(akz, "bob@acme.test", org="acme")).json()["access_token"])
    # projects.* expands to the declared projects. permissions; the team adds billing's.
    assert claims["org_perms"] == ["invoices.write", "projects.read"]
    assert claims["org_teams"] == ["finance"]

    roles = {r["key"]: r for r in (await akz.admin.get(f"{ADMIN}/org-roles"))["data"]}
    assert roles["member"]["customized"] is True and roles["owner"]["permissions"] == ["*"]
    await akz.admin.delete(f"{ADMIN}/org-roles/member")
    roles = {r["key"]: r for r in (await akz.admin.get(f"{ADMIN}/org-roles"))["data"]}
    assert roles["member"]["customized"] is False and roles["member"]["permissions"] == []

    # Removing a permission from the catalog takes it out of every role.
    await akz.admin.delete(f"{ADMIN}/org-permissions/invoices.write")
    claims = peek_claims((await _sign_in(akz, "bob@acme.test", org="acme")).json()["access_token"])
    assert claims["org_perms"] == []


async def test_seats_limit_members_and_pending_invitations(akz):
    await _org_with(akz, ("bob@acme.test", "member"))
    await akz.admin.patch(f"{ADMIN}/orgs/acme", json={"max_members": 3})
    ada = await _headers(akz, "ada@acme.test")
    first = await akz.http.post(
        "/auth/v1/orgs/acme/invitations", json={"email": "cy@acme.test"}, headers=ada
    )
    assert first.status_code == 201
    full = await akz.http.post(
        "/auth/v1/orgs/acme/invitations", json={"email": "di@acme.test"}, headers=ada
    )
    assert full.status_code == 409 and full.json()["code"] == "seat_limit"
    await _person(akz, "di@acme.test")
    with pytest.raises(ServiceError) as admin_full:
        await akz.admin.post(f"{ADMIN}/orgs/acme/members", json={"email": "di@acme.test"})
    assert admin_full.value.status == 409
    await akz.admin.patch(f"{ADMIN}/orgs/acme", json={"max_members": None})
    await akz.admin.post(f"{ADMIN}/orgs/acme/members", json={"email": "di@acme.test"})


async def test_people_join_through_a_verified_domain(akz, monkeypatch):
    await _org_with(akz)
    ada = await _headers(akz, "ada@acme.test")
    public = await akz.http.post(
        "/auth/v1/orgs/acme/domains", json={"domain": "gmail.com"}, headers=ada
    )
    assert public.status_code == 422
    claimed = await akz.http.post(
        "/auth/v1/orgs/acme/domains",
        json={"domain": "Acme.test", "join": "join", "role": "viewer"},
        headers=ada,
    )
    assert claimed.status_code == 201, claimed.text
    record = claimed.json()["dns_record"]
    assert record["name"] == "_pawabase-verification.acme.test"

    async def no_record(name):
        return []

    monkeypatch.setattr(org_access, "lookup_txt", no_record)
    missing = await akz.http.post("/auth/v1/orgs/acme/domains/acme.test/verify", headers=ada)
    assert missing.status_code == 422 and missing.json()["code"] == "dns_record_missing"

    async def the_record(name):
        return [record["value"]] if name == record["name"] else []

    monkeypatch.setattr(org_access, "lookup_txt", the_record)
    verified = await akz.http.post("/auth/v1/orgs/acme/domains/acme.test/verify", headers=ada)
    assert verified.json()["verified"] is True

    # A confirmed address at the domain joins at sign-in, with the domain's role.
    await _person(akz, "eve@acme.test")
    await _sign_in(akz, "eve@acme.test")
    members = {
        m["email"]: m["role"] for m in (await akz.admin.get(f"{ADMIN}/orgs/acme"))["members"]
    }
    assert members["eve@acme.test"] == "viewer"

    # In "suggest" mode they are offered it instead.
    await akz.http.patch(
        "/auth/v1/orgs/acme/domains/acme.test", json={"join": "suggest"}, headers=ada
    )
    await _person(akz, "fay@acme.test")
    fay = await _headers(akz, "fay@acme.test")
    offered = (await akz.http.get("/auth/v1/joinable-orgs", headers=fay)).json()["data"]
    assert [o["slug"] for o in offered] == ["acme"]
    joined = await akz.http.post("/auth/v1/joinable-orgs/acme/join", headers=fay)
    assert joined.status_code == 201 and joined.json()["role"] == "viewer"
    assert (await akz.http.get("/auth/v1/joinable-orgs", headers=fay)).json()["data"] == []

    # Another organization cannot verify the same domain.
    await _person(akz, "zed@other.test")
    await akz.admin.post(
        f"{ADMIN}/orgs", json={"slug": "other", "name": "Other", "owner_email": "zed@other.test"}
    )
    with pytest.raises(ServiceError) as taken:
        await akz.admin.post(
            f"{ADMIN}/orgs/other/domains", json={"domain": "acme.test", "verified": True}
        )
    assert taken.value.status == 409


async def test_an_organization_can_require_a_second_factor(akz):
    await _org_with(akz, ("bob@acme.test", "member"))
    await akz.admin.patch(f"{ADMIN}/orgs/acme", json={"require_mfa": True})
    refused = await _sign_in(akz, "bob@acme.test", org="acme")
    assert refused.status_code == 403 and refused.json()["code"] == "org_mfa_required"
    bob = await _headers(akz, "bob@acme.test")
    inside = await akz.http.get("/auth/v1/orgs/acme/members", headers=bob)
    assert inside.status_code == 403
    # Without a second factor, nobody can turn it on for themselves either.
    await akz.admin.patch(f"{ADMIN}/orgs/acme", json={"require_mfa": False})
    ada = await _headers(akz, "ada@acme.test")
    turn_on = await akz.http.patch(
        "/auth/v1/orgs/acme/security", json={"require_mfa": True}, headers=ada
    )
    assert turn_on.status_code == 403


async def test_a_suspended_organization_cannot_be_entered_or_changed(akz):
    await _org_with(akz)
    await akz.admin.patch(
        f"{ADMIN}/orgs/acme", json={"suspended": True, "app_metadata": {"plan": "pro"}}
    )
    assert (await _sign_in(akz, "ada@acme.test", org="acme")).status_code == 403
    ada = await _headers(akz, "ada@acme.test")
    seen = await akz.http.get("/auth/v1/orgs/acme", headers=ada)
    assert seen.status_code == 200 and seen.json()["suspended"] is True
    assert (
        await akz.http.patch("/auth/v1/orgs/acme", json={"name": "Nope"}, headers=ada)
    ).status_code == 423
    await akz.admin.patch(f"{ADMIN}/orgs/acme", json={"suspended": False})
    claims = peek_claims((await _sign_in(akz, "ada@acme.test", org="acme")).json()["access_token"])
    assert claims["org_app"] == {"plan": "pro"} and claims["org_perms"] == ["*"]


async def test_ownership_moves_and_the_activity_log_records_it(akz):
    ids = await _org_with(akz, ("bob@acme.test", "member"))
    ada = await _headers(akz, "ada@acme.test")
    moved = await akz.http.post(
        "/auth/v1/orgs/acme/transfer", json={"user_id": ids["bob@acme.test"]}, headers=ada
    )
    assert moved.status_code == 200, moved.text
    members = {
        m["email"]: m["role"] for m in (await akz.admin.get(f"{ADMIN}/orgs/acme"))["members"]
    }
    assert members == {"ada@acme.test": "admin", "bob@acme.test": "owner"}
    activity = await akz.http.get("/auth/v1/orgs/acme/audit", headers=ada)
    assert activity.status_code == 200
    actions = [e["action"] for e in activity.json()["data"]]
    assert actions[0] == "owner.transferred" and "member.added" in actions
    # Members without org:audit.read do not see it.
    await _person(akz, "cy@acme.test")
    await akz.admin.post(
        f"{ADMIN}/orgs/acme/members", json={"email": "cy@acme.test", "role": "viewer"}
    )
    cy = await _headers(akz, "cy@acme.test")
    assert (await akz.http.get("/auth/v1/orgs/acme/audit", headers=cy)).status_code == 403


async def test_environment_settings_govern_what_users_may_do(akz):
    akz.api.auth = {"directory": {"organizations": {"create": False}}}
    await _person(akz, "ada@acme.test")
    ada = await _headers(akz, "ada@acme.test")
    refused = await akz.http.post(
        "/auth/v1/orgs", json={"slug": "acme", "name": "Acme"}, headers=ada
    )
    assert refused.status_code == 403


def test_policies_read_organization_permissions_and_scope_rows_to_the_organization():
    engine = PolicyEngine()
    inside = {
        "auth": {
            "authenticated": True,
            "org_id": "01ORG",
            "org_role": "billing",
            "org_permissions": ["invoices.write"],
            "org_teams": ["finance"],
        },
        "credential": {},
    }
    plan = engine.plan(["org", "org_permission:invoices.write"], inside)
    assert plan.allowed and plan.filters == {"org_id": "01ORG"} and plan.residual is None
    assert not engine.plan("org_permission:invoices.delete", inside).allowed
    assert engine.plan("team:finance", inside).allowed
    assert engine.plan({"org_role": ["billing", "admin"]}, inside).allowed
    owner = {"auth": {**inside["auth"], "org_permissions": ["*"]}, "credential": {}}
    assert engine.plan("org_permission:anything.at_all", owner).allowed
    personal = {"auth": {"authenticated": True, "org_id": None}, "credential": {}}
    assert not engine.plan("org", personal).allowed
    assert not engine.plan("org_member", personal).allowed


async def test_studio_manages_teams_roles_domains_and_reads_activity(akz):
    """The calls Studio's organization sheet makes."""
    ids = await _org_with(akz, ("bob@acme.test", "member"))
    bob_id = ids["bob@acme.test"]
    role = await akz.admin.put(
        f"{ADMIN}/orgs/acme/roles/support",
        json={"name": "Support", "permissions": ["org:members.invite"]},
    )
    assert role["source"] == "organization"
    team = await akz.admin.put(
        f"{ADMIN}/orgs/acme/teams/helpdesk", json={"name": "Helpdesk", "role": "support"}
    )
    assert team["role"] == "support"
    await akz.admin.put(f"{ADMIN}/orgs/acme/teams/helpdesk/members/{bob_id}", json={})
    claims = peek_claims((await _sign_in(akz, "bob@acme.test", org="acme")).json()["access_token"])
    assert claims["org_perms"] == ["org:members.invite"] and claims["org_teams"] == ["helpdesk"]

    # A role a team still carries cannot be deleted; taking it off the team frees it.
    with pytest.raises(ServiceError) as held:
        await akz.admin.delete(f"{ADMIN}/orgs/acme/roles/support")
    assert held.value.status == 409
    await akz.admin.put(
        f"{ADMIN}/orgs/acme/teams/helpdesk", json={"name": "Helpdesk", "role": None}
    )
    await akz.admin.delete(f"{ADMIN}/orgs/acme/teams/helpdesk/members/{bob_id}")
    await akz.admin.delete(f"{ADMIN}/orgs/acme/roles/support")

    added = await akz.admin.post(f"{ADMIN}/orgs/acme/domains", json={"domain": "acme.test"})
    assert added["verified"] is False and added["dns_record"]
    marked = await akz.admin.patch(
        f"{ADMIN}/orgs/acme/domains/acme.test", json={"verified": True, "join": "join"}
    )
    assert marked["verified"] is True and marked["dns_record"] is None

    detail = await akz.admin.get(f"{ADMIN}/orgs/acme")
    assert detail["teams"][0]["members"] == [] and detail["domains"][0]["join"] == "join"
    first = await akz.admin.get(f"{ADMIN}/orgs/acme/audit", params={"limit": 3})
    assert len(first["data"]) == 3 and first["next"]
    older = await akz.admin.get(
        f"{ADMIN}/orgs/acme/audit", params={"limit": 3, "before": first["next"]}
    )
    assert older["data"] and older["data"][0]["id"] < first["data"][-1]["id"]
    await akz.admin.delete(f"{ADMIN}/orgs/acme/teams/helpdesk")
