"""A flow that sends an email in a project without Mail: the step fails and says so, and nothing is queued or asked."""

import pytest

from flowrun.platform.clients import ServiceError

FLOW = {
    "name": "greet",
    "status": "published",
    "definition": {
        "nodes": [
            {"id": "start", "data": {"block": "trigger.manual", "config": {}}},
            {"id": "mail", "data": {"block": "mail.send", "config": {"to": "a@b.test", "subject": "Hi", "text": "Hi"}}},
        ],
        "edges": [{"source": "start", "target": "mail"}],
    },
}


async def test_the_step_says_mail_is_turned_off(api, flowrun, instance):
    await api.studio.post("/flows/v1/manage/flows", json=FLOW)
    working = await api.studio.post("/flows/v1/manage/flows/greet/run", json={"input": {}})
    assert working["status"] == "succeeded"
    await api.drain()
    assert [m["to"] for m in instance.others.mail] == [["a@b.test"]]
    flowrun.settings.mail_url = ""
    failed = await api.studio.post("/flows/v1/manage/flows/greet/run", json={"input": {}})
    assert failed["status"] == "failed" and "Mail is turned off in this project" in str(failed)


async def test_a_message_is_handed_to_the_mail_service(flowrun, instance):
    await flowrun.services.send_mail({"to": ["a@b.test"], "subject": "Hi", "text": "Hi"})
    assert instance.others.mail[0]["subject"] == "Hi"
    flowrun.settings.mail_url = ""
    with pytest.raises(ServiceError, match="turned off"):
        await flowrun.services.send_mail({"to": ["a@b.test"], "subject": "Hi", "text": "Hi"})
    assert len(instance.others.mail) == 1
