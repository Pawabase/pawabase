"""A project without Mail, and one whose Mail does not answer: everything else carries on."""

import pytest

from tests.observe.conftest import WORLD, JobRun

ENV = "/platform/v1/envs/development"


@pytest.fixture
def without_mail(api):
    api.settings.off = "mail"
    WORLD.mail.handle = lambda request: pytest.fail(f"asked for {request.url.path}")


async def _pages(api):
    out = {}
    for path in ("overview", "configuration", "observability/system", "service-health", "advisor", "plan-usage"):
        out[path] = await api.studio.get(f"{ENV}/{path}")
    return out


async def test_a_project_without_mail_asks_nobody_about_it(api, without_mail):
    pages = await _pages(api)
    assert pages["overview"]["last_24h"]["mail"] == 0 and pages["overview"]["unavailable"] == []
    assert pages["observability/system"]["mail"]["totals"]["total"] == 0
    assert "mail" not in [s["service"] for s in pages["service-health"]["data"] if s["label"] == "Mail"]
    headers = api.idhub.headers(secret=True)
    assert (await api.http.get("/ops/v1/traces/failures", headers=headers)).json()["counts"]["mail"] == 0
    assert (await api.http.get("/ops/v1/traces/mail:x", headers=headers)).status_code == 404
    erased = await api.http.post("/ops/v1/privacy/erase", headers=headers, json={"email": "ada@example.com"})
    assert erased.json() == {"requests": 0, "emails": 0}
    assert (await api.http.get("/studio/v1/capabilities", headers=headers)).json()["features"]["mail"] is False


async def test_an_alarm_still_fires_without_mail_and_says_why_nobody_was_told(api, without_mail):
    rule = await api.studio.post(f"{ENV}/alarms", json={"name": "failing", "metric": "jobs_failed", "comparison": "gt", "threshold": 0, "window_minutes": 60, "recipients": ["ops@example.com"]})
    await JobRun.create(id="a", queue="default", job="X", status="failed")
    changed = (await api.studio.post(f"{ENV}/alarms/{rule['id']}/check"))["changed"]
    assert changed["to_state"] == "alarm" and changed["notified"] is False


async def test_a_mail_service_that_is_down_only_takes_its_own_numbers_with_it(api):
    WORLD.down.add("mail")
    pages = await _pages(api)
    assert pages["overview"]["last_24h"]["mail"] is None and "mail" in pages["overview"]["unavailable"]
    assert "mail" in pages["observability/system"]["unavailable"]
    # A person asked to be forgotten: that is never quietly skipped.
    erased = await api.http.post("/ops/v1/privacy/erase", headers=api.idhub.headers(secret=True), json={"email": "ada@example.com"})
    assert erased.status_code == 503
