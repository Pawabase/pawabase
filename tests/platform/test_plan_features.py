"""A plan can switch a feature off for a project (projects/features.py); the management plane refuses it with ``plan_feature``."""

import pytest

from pawabase_server.core.clients import ServiceError
from pawabase_server.projects.features import FEATURES, LOCK_KEYS, feature_for, is_locked, lock_key
from pawabase_server.projects.manager import validate_limits
from tests.platform.test_plan_limits import ENV, plan


def locked(error: ServiceError, feature: str) -> None:
    assert error.status == 403, error
    assert "plan_feature" in str(error.body) and feature in str(error.body), error.body


def test_every_lock_is_a_known_project_limit():
    assert validate_limits({key: 1 for key in LOCK_KEYS}) == {key: 1 for key in LOCK_KEYS}
    assert is_locked({lock_key("backups"): 1}, "backups")
    assert not is_locked({}, "backups") and not is_locked(None, "export")


def test_the_gate_names_the_feature_a_call_needs():
    base = "/platform/v1/envs/development"
    assert feature_for("POST", f"{base}/snapshots") == ("development", "backups")
    assert feature_for("GET", f"{base}/snapshots") is None
    assert feature_for("GET", f"{base}/snapshots/abc/download") == ("development", "backups")
    assert feature_for("GET", f"{base}/resources/orders/export") == ("development", "export")
    assert feature_for("GET", f"{base}/resources/orders") is None
    assert feature_for("POST", f"{base}/auth/sso-connections") == ("development", "sso")
    assert feature_for("GET", f"{base}/auth/sso-connections") is None
    assert feature_for("POST", f"{base}/promote") == ("development", "promote")
    assert feature_for("GET", "/platform/v1/envs") is None
    assert feature_for("GET", f"{base}/requests") is None
    assert feature_for("GET", f"{base}/requests/req-1") == ("development", "request_details")
    assert {
        feature_for(m, f"{base}/{p}")[1] for m, p in [("POST", "ai/models"), ("POST", "agent-runs")]
    } == {"ai"}
    assert set(FEATURES) >= {
        "backups",
        "export",
        "ai",
        "sso",
        "machines",
        "bot_protection",
        "org_access",
        "promote",
    }


async def test_a_project_with_no_locks_keeps_everything(api):
    await plan(api, max_backups=5)
    assert (await api.studio.get(f"{ENV}/snapshots"))["data"] == []
    await api.studio.post(f"{ENV}/snapshots", json={"name": "open"})


async def test_locked_backups_and_export_answer_plan_feature(api):
    await plan(api, **{lock_key("backups"): 1, lock_key("export"): 1})
    with pytest.raises(ServiceError) as error:
        await api.studio.post(f"{ENV}/snapshots", json={"name": "no"})
    locked(error.value, "backups")
    assert "Starter" in str(error.value.body)
    with pytest.raises(ServiceError) as error:
        await api.studio.get(f"{ENV}/backup")
    locked(error.value, "backups")
    with pytest.raises(ServiceError) as error:
        await api.studio.get(f"{ENV}/blueprint")
    locked(error.value, "export")
    # reading what is there still works, so the page can draw itself
    assert "data" in await api.studio.get(f"{ENV}/snapshots")


async def test_unlocking_restores_the_feature(api):
    await plan(api, **{lock_key("backups"): 1})
    with pytest.raises(ServiceError):
        await api.studio.post(f"{ENV}/snapshots", json={"name": "no"})
    await plan(api, max_backups=5)
    await api.studio.post(f"{ENV}/snapshots", json={"name": "yes"})


async def test_a_locked_plan_lists_requests_but_does_not_open_one(api):
    await plan(api, **{lock_key("request_details"): 1})
    assert "data" in await api.studio.get(f"{ENV}/requests")
    with pytest.raises(ServiceError) as error:
        await api.studio.get(f"{ENV}/requests/anything")
    locked(error.value, "request_details")
