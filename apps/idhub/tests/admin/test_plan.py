"""The plan: set with the platform's admin token, read by every service, out of the owner's reach."""

import pytest

from ..support.harness import ADMIN


@pytest.fixture
def admin():
    return {"x-idhub-admin": ADMIN}


async def put(akz, headers, **body):
    return await akz.raw.put("/platform/v1/plan", json={"name": "Free", "limits": {"max_users_per_month": 1, "analytics_days": 1}, "without": ["sso"], **body}, headers=headers)


async def settings(akz):
    return (await akz.raw.get("/platform/v1/settings", headers=akz.service_headers())).json()


async def test_only_the_platform_sets_the_plan(akz, admin):
    assert (await put(akz, akz.service_headers())).status_code == 403
    assert "project_limits" not in (await settings(akz))["settings"]
    assert (await put(akz, admin)).status_code == 200
    held = (await settings(akz))["settings"]["project_limits"]
    assert held == {"max_users_per_month": 1, "analytics_days": 1, "plan": "Free", "without": ["sso"]}


async def test_the_owner_cannot_write_it_through_the_settings(akz, admin):
    await put(akz, admin)
    more = {"max_users_per_month": 10**9}
    reply = await akz.raw.patch("/platform/v1/settings", json={"settings": {"project_limits": more, "timezone": "Africa/Lagos"}, "auth": {"project_limits": more}}, headers=akz.service_headers())
    assert reply.status_code == 200, reply.text
    held = await settings(akz)
    assert held["settings"]["project_limits"]["max_users_per_month"] == 1 and held["settings"]["timezone"] == "Africa/Lagos"
    assert "project_limits" not in held["auth"]


async def test_the_limits_hold(akz, admin):
    await put(akz, admin)
    first = await akz.http.post("/auth/v1/signup", json={"email": "ada@example.com", "password": "correct-horse-1"}, headers=akz.headers())
    second = await akz.http.post("/auth/v1/signup", json={"email": "ben@example.com", "password": "correct-horse-1"}, headers=akz.headers())
    assert first.status_code < 300 and second.status_code == 403 and second.json()["error"] == "quota_exceeded"
    insights = await akz.raw.get("/auth/v1/manage/insights?minutes=10080", headers=akz.service_headers())
    assert insights.status_code == 403 and insights.json()["error"] == "plan_needed"


async def test_what_the_plan_leaves_out_is_refused(akz, admin):
    body = {"organization": "acme", "name": "acme-sso", "type": "oidc", "settings": {}}
    await put(akz, admin)
    reply = await akz.raw.post("/auth/v1/manage/sso-connections", json=body, headers=akz.service_headers())
    assert reply.status_code == 403 and reply.json()["details"] == {"needs": "sso"}, reply.text
    assert (await put(akz, admin, without=["nonsense"])).status_code == 422
