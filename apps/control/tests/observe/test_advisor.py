"""The advisor reports what an application owner can act on, never the installation's own processes."""

from datetime import UTC, datetime

from control.observe import registry
from control.observe.requests.models import RequestLog
from tests.observe.conftest import WORLD

ENV = "/platform/v1/envs/development"


async def test_a_healthy_environment_is_all_clear(api):
    report = await api.studio.get(f"{ENV}/advisor")
    assert report["findings"] == []
    assert report["window_minutes"] == 60


async def test_failing_requests_and_jobs_are_reported(api):
    now = datetime.now(UTC)
    for i in range(30):
        await RequestLog.create(
            request_id=f"r{i}",
            service="api",
            method="GET",
            path="/rest/v1/orders",
            status=500 if i < 10 else 200,
            started_at=now.isoformat(),
        )
    WORLD.functions = {"work": {"finished": 10, "failed": 5}}
    report = await api.studio.get(f"{ENV}/advisor")
    areas = {f["area"]: f for f in report["findings"]}
    assert areas["requests"]["severity"] == "critical" and "33%" in areas["requests"]["message"]
    assert areas["jobs"]["severity"] == "critical"
    assert areas["requests"]["page"].startswith("observability")


async def test_limits_close_to_full_are_reported(api, monkeypatch):
    api.world.project["settings"]["limits"] = {"MAX_API_KEYS_PER_ENVIRONMENT": 2}
    registry.forget(api.control)
    api.world.keys["development"] = [{"id": "k1", "name": "a"}, {"id": "k2", "name": "b"}]
    active = len(api.world.keys["development"])
    report = await api.studio.get(f"{ENV}/advisor")
    keys = next(entry for entry in report["limits"] if entry["key"] == "api_keys")
    assert keys["limit"] == 2 and keys["used"] == active
    if active >= 2:
        finding = next(f for f in report["findings"] if f["area"] == "limits")
        assert finding["severity"] == "critical" and "API keys" in finding["title"]


async def test_one_unreadable_source_does_not_fail_the_advisor(api, monkeypatch):
    from control.observe.health import advisor

    async def broken(*args, **kwargs):
        raise RuntimeError("functions is unreachable")

    monkeypatch.setattr(advisor, "_system", broken)
    report = await api.studio.get(f"{ENV}/advisor")
    assert report["unavailable"] == ["system"]
    assert report["findings"] == []
    assert "limits" in report
