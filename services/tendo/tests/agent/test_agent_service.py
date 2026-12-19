"""The agent service: keys, this instance's project, and the metrics."""

from datetime import UTC, datetime

from tendo.access import keys
from tendo.access.models import AgentKey


async def make_key(role="admin"):
    full, _ = await keys.create_key("test", role)
    return {"authorization": f"Bearer {full}"}


async def test_nothing_but_health_is_open(api):
    assert (await api.http.get("/health")).status_code == 200
    assert (await api.http.get("/healthz")).status_code == 200
    assert (await api.http.get("/agent/v1/projects")).status_code == 401
    bad = await api.http.get("/agent/v1/projects", headers={"authorization": "Bearer pbag_x_y"})
    assert bad.status_code == 401 and bad.json()["error"] == "invalid_api_key"


async def test_a_key_is_shown_once_stored_hashed_and_can_be_revoked(api):
    full, key = await keys.create_key("cloud")
    assert full.startswith("pbag_") and full.split("_", 2)[2] not in key.secret_hash
    assert (await keys.authenticate(full)).id == key.id
    assert await keys.authenticate(full + "x") is None
    await keys.revoke_key(key.id)
    assert await keys.authenticate(full) is None
    assert await AgentKey.filter(id=key.id).count() == 1


async def test_a_read_key_cannot_change_anything(api):
    headers = await make_key("read")
    assert (await api.http.get("/agent/v1/projects", headers=headers)).status_code == 200
    denied = await api.http.patch("/agent/v1/projects/local", json={"name": "Nope"}, headers=headers)
    assert denied.status_code == 403


async def test_the_platform_token_opens_the_agent_door(api):
    shown = await api.http.get("/agent/v1/projects/local", headers=api.agent_headers())
    assert shown.status_code == 200
    assert shown.json()["id"] == "local"


async def test_environments_and_limits_can_be_changed(api):
    headers = api.agent_headers()
    env = await api.http.post("/agent/v1/projects/local/environments", json={"slug": "production"}, headers=headers)
    assert env.status_code in (200, 201) and env.json()["slug"] == "production"
    patched = await api.http.patch(
        "/agent/v1/projects/local", json={"name": "Shop 2", "limits": {"rate_limit": 10}}, headers=headers
    )
    assert patched.json()["name"] == "Shop 2" and patched.json()["limits"]["rate_limit"] == 10


async def test_creating_or_removing_projects_is_not_served(api):
    headers = api.agent_headers()
    assert (await api.http.post("/agent/v1/projects", json={"id": "x", "name": "X", "slug": "x"}, headers=headers)).status_code in (404, 405)
    assert (await api.http.delete("/agent/v1/projects/local", headers=headers)).status_code in (404, 405)


async def test_usage_reports_this_months_billable_numbers(api):
    api.owners.usage = {"requests": 0, "users": 0, "flow_runs": 42, "emails": 7, "file_bytes": 12345, "realtime_messages": 0}
    report = (await api.http.get("/agent/v1/usage", headers=api.agent_headers())).json()
    assert report["period"] == datetime.now(UTC).strftime("%Y-%m")
    row = next(p for p in report["projects"] if p["id"] == "local")
    assert row["flow_runs"] == 42 and row["emails"] == 7 and row["file_bytes"] == 12345
    assert row["requests"] == 0 and row["users"] == 0 and row["realtime_messages"] == 0


async def test_metrics_count_the_project_errors_and_failed_jobs(api):
    api.owners.requests = {
        "environments": {"development": {"requests": 4, "server_errors": 1, "client_errors": 0, "error_rate": 0.25, "avg_ms": 10}},
        "top_failing_routes": [{"env": "development", "route": "/x", "status": 500, "count": 1}],
        "recent": [],
    }
    api.owners.jobs = {
        "jobs": {"by_status": {"failed": 1, "completed": 1}, "total": 2, "failure_rate": 0.5, "waiting_or_running": 0, "top_failing": [{"job": "SendMail", "count": 1}]},
        "failed_jobs_stored": 1,
        "flows": {"by_status": {}, "failure_rate": None},
        "webhooks": {"by_status": {}, "failure_rate": None},
        "workers": {"alive": 0, "known": 0, "kinds": []},
        "failed_by_env": {"development": 1},
    }
    headers = api.agent_headers()
    report = (await api.http.get("/agent/v1/metrics?minutes=30", headers=headers)).json()
    assert report["projects"]["total"] == 1
    assert report["traffic"]["requests"] == 4 and report["traffic"]["error_rate"] == 0.25
    assert report["jobs"]["jobs"]["by_status"] == {"failed": 1, "completed": 1}
    assert report["jobs"]["jobs"]["top_failing"] == [{"job": "SendMail", "count": 1}]
    assert report["host"]["cpus"]
    mine = (await api.http.get("/agent/v1/metrics/projects/local", headers=headers)).json()
    assert mine["requests"] == 4 and mine["server_errors"] == 1 and mine["failed_jobs"] == 1
    failing = (await api.http.get("/agent/v1/metrics/errors", headers=headers)).json()
    assert failing["top_failing_routes"][0]["route"] == "/x"
    prom = await api.http.get("/agent/v1/metrics/prometheus", headers=headers)
    assert "pawabase_projects 1" in prom.text
    assert (await api.http.get("/agent/v1/metrics/projects/none", headers=headers)).status_code == 404
