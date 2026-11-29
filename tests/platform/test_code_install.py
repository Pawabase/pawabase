"""Installing an app written in .pwa: new environments, or an empty one."""

from __future__ import annotations

import pytest

from pawabase_server.core.clients import ServiceError
from tests.platform.test_code_app import APP

PLATFORM = "/platform/v1"


async def test_check_says_what_an_app_needs(api):
    report = await api.studio.post(f"{PLATFORM}/code/check", json={"files": {"app.pwa": APP}})
    assert report["ok"], report["errors"]
    assert report["counts"]["resource"] == 1 and report["counts"]["seed_rows"] == 2
    assert [v["name"] for v in report["variables"]] == ["SITE_URL", "PAY_KEY"]


async def test_installing_builds_new_environments_with_their_own_values(api):
    made = await api.studio.post(
        f"{PLATFORM}/code/install",
        json={
            "files": {"app.pwa": APP},
            "variables": {"PAY_KEY": "k"},
            "environments": ["shop-dev", "production"],
        },
    )
    assert made["environments"] == ["shop-dev", "production"]
    dev = await api.studio.get(f"{PLATFORM}/envs/shop-dev/mail-templates/welcome")
    live = await api.studio.get(f"{PLATFORM}/envs/production/mail-templates/welcome")
    assert dev["subject"] == "Visit https://example.com"
    assert live["subject"] == "Visit https://shop.example"
    # Sample rows go into the first environment only.
    assert (
        len((await api.studio.get(f"{PLATFORM}/envs/shop-dev/resources/products/records"))["data"])
        == 2
    )
    assert (await api.studio.get(f"{PLATFORM}/envs/production/resources/products/records"))[
        "data"
    ] == []


async def test_installing_into_an_environment_needs_it_empty(api):
    body = {"files": {"app.pwa": APP}, "variables": {"PAY_KEY": "k"}}
    made = await api.studio.post(f"{PLATFORM}/envs/development/code/install", json=body)
    assert made["environment"] == "development"
    with pytest.raises(ServiceError) as again:
        await api.studio.post(f"{PLATFORM}/envs/development/code/install", json=body)
    assert again.value.status == 409


async def test_a_bad_app_leaves_nothing_behind(api):
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(
            f"{PLATFORM}/code/install",
            json={
                "files": {"a.pwa": 'org_permission "Not:Valid" { description: "x" }'},
                "environments": ["doomed"],
            },
        )
    assert refused.value.status == 422
    names = [e["name"] for e in (await api.studio.get(f"{PLATFORM}/envs"))["data"]]
    assert "doomed" not in names
