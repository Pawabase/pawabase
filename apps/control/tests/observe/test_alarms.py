"""Alarms, metrics and log search."""

from control.observe.health import insights
from tests.observe.conftest import WORLD

ENV = "/platform/v1/envs/development"


def _failed_job():
    WORLD.functions = {"work": {"finished": 1, "failed": 1}}


async def _alarm(api, **extra):
    body = {
        "name": "jobs failing",
        "metric": "jobs_failed",
        "comparison": "gt",
        "threshold": 0,
        "window_minutes": 60,
        "recipients": ["ops@example.com"],
        **extra,
    }
    return await api.studio.post(f"{ENV}/alarms", json=body)


async def test_an_alarm_fires_mails_the_recipients_and_recovers(api):
    rule = await _alarm(api)
    first = await api.studio.post(f"{ENV}/alarms/{rule['id']}/check")
    assert first["alarm"]["state"] == "ok" and first["changed"]["to_state"] == "ok"
    assert len(WORLD.mail.rows) == 0  # the first look is not news

    _failed_job()
    fired = await api.studio.post(f"{ENV}/alarms/{rule['id']}/check")
    assert fired["alarm"]["state"] == "alarm" and fired["changed"]["notified"] is True
    mail = WORLD.mail.rows[0]
    assert mail["to"] == ["ops@example.com"] and "[ALARM] jobs failing" in mail["subject"] and mail["source"] == "alerts"

    WORLD.functions = {}
    healed = await api.studio.post(f"{ENV}/alarms/{rule['id']}/check")
    assert healed["alarm"]["state"] == "ok"
    assert len(WORLD.mail.rows) == 2
    history = (await api.studio.get(f"{ENV}/alarms/{rule['id']}/events"))["data"]
    assert [e["to_state"] for e in history] == ["ok", "alarm", "ok"]


async def test_several_breaches_in_a_row_are_needed_when_asked(api):
    rule = await _alarm(api, name="patient", breaches_needed=2)
    _failed_job()
    one = await api.studio.post(f"{ENV}/alarms/{rule['id']}/check")
    assert one["alarm"]["state"] == "ok" and one["alarm"]["breach_count"] == 1
    two = await api.studio.post(f"{ENV}/alarms/{rule['id']}/check")
    assert two["alarm"]["state"] == "alarm"


async def test_a_muted_alarm_changes_state_without_mailing(api):
    rule = await _alarm(api, name="quiet")
    await api.studio.patch(f"{ENV}/alarms/{rule['id']}", json={"mute_minutes": 30})
    _failed_job()
    result = await api.studio.post(f"{ENV}/alarms/{rule['id']}/check")
    assert result["alarm"]["state"] == "alarm" and result["alarm"]["muted"] is True
    assert result["changed"]["notified"] is False
    assert len(WORLD.mail.rows) == 0


async def test_an_alarm_made_for_flows_watches_functions_now(api):
    rule = await _alarm(api, name="older", metric="function_failures")
    WORLD.functions = {"runs": {"total": 4, "failed": 2}}
    assert (await api.studio.post(f"{ENV}/alarms/{rule['id']}/check"))["alarm"]["last_value"] == 2
    assert insights.RENAMED["flow_failures"] == "function_failures"
