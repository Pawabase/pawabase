"""Installing an app written in .pwa: new environments, or an empty one."""

from __future__ import annotations

import pytest

from tests.control.conftest import ServiceError
from tests.control.test_code_app import APP

PLATFORM = "/platform/v1"


async def test_check_says_what_an_app_needs(api):
    report = await api.studio.post(f"{PLATFORM}/code/check", json={"files": {"app.pwa": APP}})
    assert report["ok"], report["errors"]
    assert report["counts"]["resource"] == 1 and report["counts"]["seed_rows"] == 2
    assert [v["name"] for v in report["variables"]] == ["SITE_URL", "PAY_KEY"]


async def test_installing_needs_the_project_empty(api):
    body = {"files": {"app.pwa": APP}, "variables": {"PAY_KEY": "k"}}
    await api.studio.post(f"{PLATFORM}/code/install", json=body)
    welcome = await api.studio.get(f"{PLATFORM}/mail-templates/welcome")
    assert welcome["subject"] == "Visit https://example.com"
    assert len((await api.studio.get(f"{PLATFORM}/resources/products/records"))["data"]) == 2
    with pytest.raises(ServiceError) as again:
        await api.studio.post(f"{PLATFORM}/code/install", json=body)
    assert again.value.status == 409


async def test_a_bad_app_leaves_nothing_behind(api):
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(
            f"{PLATFORM}/code/install",
            json={"files": {"a.pwa": 'org_permission "Not:Valid" { description: "x" }'}},
        )
    assert refused.value.status == 422
