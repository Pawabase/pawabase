"""The installation-wide numbers and traces tendo's agent reads."""

from datetime import UTC, datetime, timedelta

from nesto.observe.requests.models import RequestLog

ENV = "development"


async def test_request_metrics_count_each_environment(api):
    now = datetime.now(UTC)
    await RequestLog.create(
        request_id="ok-1", service="tablo", env=ENV, method="GET", path="/rest/v1/notes", route="/rest/v1/notes",
        status=200, duration_ms=12.0, started_at=(now - timedelta(seconds=5)).isoformat(),
    )
    await RequestLog.create(
        request_id="bad-1", service="tablo", env=ENV, method="POST", path="/rest/v1/notes", route="/rest/v1/notes",
        status=500, duration_ms=40.0, started_at=(now - timedelta(seconds=4)).isoformat(), error="boom",
    )
    report = await api.studio.get("/internal/v1/metrics/requests", params={"minutes": 60})
    row = report["environments"][ENV]
    assert row["requests"] == 2 and row["server_errors"] == 1 and row["client_errors"] == 0
    assert row["error_rate"] == 0.5
    assert report["top_failing_routes"][0]["route"] == "/rest/v1/notes"
    assert report["recent"][0]["request_id"] == "bad-1"


async def test_usage_metrics_sum_this_month(api):
    api.world.storage_bytes[ENV] = 2048
    report = await api.studio.get("/internal/v1/metrics/usage")
    assert report["file_bytes"] == 2048
    assert {"requests", "bandwidth_bytes", "users", "flow_runs", "emails", "realtime_messages", "builder_extra"} <= set(report)


async def test_internal_traces_answer_like_ops(api):
    now = datetime.now(UTC)
    await RequestLog.create(
        request_id="trace-1", service="tablo", env=ENV, method="GET", path="/rest/v1/notes", route="/rest/v1/notes",
        status=500, duration_ms=9.0, started_at=(now - timedelta(seconds=2)).isoformat(), error="nope",
    )
    failures = await api.studio.get("/internal/v1/traces/failures", params={"minutes": 60})
    assert any(item.get("trace") == "trace-1" for item in failures["data"])
    one = await api.studio.get("/internal/v1/traces/trace-1")
    assert one
