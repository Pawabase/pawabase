"""Sendly's tile: installed when the project's mail goes out with its own account, and gone when the project has no Mail."""

import httpx
import pytest

from tests.fake_mail import FakeMail

ENV = "/platform/v1/envs/development"


@pytest.fixture
def mail(api) -> FakeMail:
    fake = FakeMail()

    def handle(request):
        return fake.handle(request) if request.url.host == "mail" else api.instance.handle(request)

    api.control.http = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    return fake


async def tile(api):
    return next((item for item in (await api.studio.get(f"{ENV}/integrations"))["data"] if item["key"] == "sendly"), None)


async def test_sendly_is_installed_with_the_projects_own_key(api, mail):
    before = await tile(api)
    assert (before["installed"], before["connected"], before["mode"]) == (False, False, None)
    mail.provider = {"configured": True, "suppressed": False, "provider": "sendly", "sendly": {"valid": True, "mode": "live"}}
    after = await tile(api)
    assert (after["installed"], after["connected"], after["mode"]) == (True, True, "live")


async def test_there_is_no_sendly_without_mail(api, mail):
    api.settings.off = "mail"
    assert await tile(api) is None
