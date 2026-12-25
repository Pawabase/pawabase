"""A flow that sends an email in a project without Mail: the step says so, and nothing is asked."""

import pytest

from flowrun.platform.clients import ServiceError


async def test_sending_says_mail_is_turned_off(flowrun, instance):
    flowrun.settings.mail_url = ""
    with pytest.raises(ServiceError, match="Mail is turned off in this project"):
        await flowrun.services.send_mail({"to": ["a@b.test"], "subject": "Hi", "text": "Hi"})
    assert instance.others.mail == []


async def test_it_is_handed_to_the_mail_service(flowrun, instance):
    await flowrun.services.send_mail({"to": ["a@b.test"], "subject": "Hi", "text": "Hi"})
    assert instance.others.mail[0]["subject"] == "Hi"
