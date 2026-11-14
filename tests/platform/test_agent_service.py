"""The agent service: keys, project creation and removal, and the metrics, against a real application on SQLite."""

import json

import pytest
from sillo.testclient import AsyncTestClient

from pawabase_server.agent.service import keys
from pawabase_server.agent.service.app import create_agent_app
from pawabase_server.agent.service.cli import credentials
from pawabase_server.db.models import AgentKey, ApiKey, Environment, JobRun, Project, RequestLog

PROJECT = "01JTESTPROJECT00000000001"


@pytest.fixture
async def service(settings, tmp_path, monkeypatch):
    settings.agent_secret_seed = "seed-for-derived-role-passwords-0123456789"
    settings.agent_database_host = "data"
    monkeypatch.setenv(
        "PAWABASE_AGENT_DATABASES",
        json.dumps({"data": f"sqlite://{tmp_path}/{{database}}/{{{{env}}}}.db"}),
    )
    app = create_agent_app(settings)
    await app._startup()
    client = AsyncTestClient(app, base_url="http://agent.test")
    try:
        yield client
    finally:
        await client.aclose()
        await app._shutdown()


async def make_key(role="admin"):
    from pawabase_server.agent.service.app import create_agent_app  # noqa: F401

    full, _ = await keys.create_key("test", role)
    return {"authorization": f"Bearer {full}"}


async def test_nothing_but_health_is_open(service):
    assert (await service.get("/health")).status_code == 200
    assert (await service.get("/agent/v1/projects")).status_code == 401
    bad = await service.get("/agent/v1/projects", headers={"authorization": "Bearer pbag_x_y"})
    assert bad.status_code == 401 and bad.json()["error"] == "invalid_api_key"


async def test_a_key_is_shown_once_stored_hashed_and_can_be_revoked(service, settings):
    from pawabase_server.db.database import database

    async with database(settings):
        full, key = await keys.create_key("cloud")
        assert full.startswith("pbag_") and full.split("_", 2)[2] not in key.secret_hash
        assert (await keys.authenticate(full)).id == key.id
        assert await keys.authenticate(full + "x") is None
        await keys.revoke_key(key.id)
        assert await keys.authenticate(full) is None
        assert await AgentKey.filter(id=key.id).count() == 1


async def test_a_read_key_cannot_change_anything(service):
    headers = await make_key("read")
    assert (await service.get("/agent/v1/projects", headers=headers)).status_code == 200
    denied = await service.post(
        "/agent/v1/projects",
        json={"id": PROJECT, "name": "Shop", "slug": "shop"},
        headers=headers,
    )
    assert denied.status_code == 403


async def test_creating_a_project_makes_it_ready_and_asking_again_changes_nothing(service):
    headers = await make_key()
    body = {"id": PROJECT, "name": "Shop", "slug": "shop-one", "limits": {"rate_limit": 50}}
    first = await service.post("/agent/v1/projects", json=body, headers=headers)
    assert first.status_code == 201, first.text
    made = first.json()
    assert made["ready"] is True and made["created"] is True
    assert made["environment"]["slug"] == "development" and "keys" not in made["environment"]
    assert (
        await ApiKey.filter(environment__project_id=PROJECT).count() == 0
    )  # no key nobody can read, using up the plan's limit
    assert made["names"]["database"].endswith("_app")

    again = await service.post("/agent/v1/projects", json=body, headers=headers)
    assert again.status_code == 200 and again.json()["created"] is False
    assert await Project.filter(slug="shop-one").count() == 1
    assert await Environment.filter(project_id=PROJECT).count() == 1

    shown = await service.get(f"/agent/v1/projects/{PROJECT}", headers=headers)
    assert shown.json()["database"]["status"] == "ready"
    assert (await service.get("/agent/v1/projects/shop-one/status", headers=headers)).json()[
        "ready"
    ]
    assert (await service.get("/agent/v1/projects/nope", headers=headers)).status_code == 404


async def test_keys_come_back_only_when_asked_for(service):
    headers = await make_key()
    made = await service.post(
        "/agent/v1/projects",
        json={"id": PROJECT, "name": "Shop", "slug": "shop-two", "return_keys": True},
        headers=headers,
    )
    assert set(made.json()["environment"]["keys"]) == {"publishable", "secret"}
    # One pair for the whole project, reaching every environment of it.
    keys = await ApiKey.filter(project_id=PROJECT, revoked_at=None)
    assert len(keys) == 2 and all(k.environments == [] for k in keys)


async def test_a_project_gets_its_keys_once_and_only_for_a_caller_who_receives_them(service):
    headers = await make_key()
    await service.post(
        "/agent/v1/projects",
        json={"id": PROJECT, "name": "Shop", "slug": "shop-three"},
        headers=headers,
    )
    quiet = await service.post(
        f"/agent/v1/projects/{PROJECT}/environments", json={"slug": "staging"}, headers=headers
    )
    assert quiet.status_code == 201, quiet.text
    assert not quiet.json().get("keys") and await ApiKey.filter(project_id=PROJECT).count() == 0
    loud = await service.post(
        f"/agent/v1/projects/{PROJECT}/environments",
        json={"slug": "qa", "return_keys": True},
        headers=headers,
    )
    assert loud.status_code == 201, loud.text
    # The project's pair is made once, for the whole project: it reaches qa, staging and any environment added later.
    assert set(loud.json()["keys"]) == {"publishable", "secret"}
    pair = await ApiKey.filter(project_id=PROJECT, revoked_at=None)
    assert len(pair) == 2 and all(k.environments == [] for k in pair)
    again = await service.post(
        f"/agent/v1/projects/{PROJECT}/environments",
        json={"slug": "uat", "return_keys": True},
        headers=headers,
    )
    assert again.status_code == 201 and not again.json().get("keys")
    assert await ApiKey.filter(project_id=PROJECT).count() == 2


async def test_a_slug_belongs_to_one_project(service):
    headers = await make_key()
    await service.post(
        "/agent/v1/projects", json={"id": PROJECT, "name": "A", "slug": "taken"}, headers=headers
    )
    clash = await service.post(
        "/agent/v1/projects",
        json={"id": "01JTESTPROJECT00000000002", "name": "B", "slug": "taken"},
        headers=headers,
    )
    assert clash.status_code == 409 and clash.json()["error"] == "slug_taken"


async def test_environments_and_limits_can_be_changed(service):
    headers = await make_key()
    await service.post(
        "/agent/v1/projects",
        json={"id": PROJECT, "name": "Shop", "slug": "shop-three"},
        headers=headers,
    )
    env = await service.post(
        f"/agent/v1/projects/{PROJECT}/environments", json={"slug": "production"}, headers=headers
    )
    assert env.status_code == 201 and env.json()["slug"] == "production"
    patched = await service.patch(
        f"/agent/v1/projects/{PROJECT}",
        json={"name": "Shop 2", "limits": {"rate_limit": 10}},
        headers=headers,
    )
    assert patched.json()["name"] == "Shop 2" and patched.json()["limits"]["rate_limit"] == 10


async def test_deleting_a_project_removes_it_and_its_environments(service):
    headers = await make_key()
    await service.post(
        "/agent/v1/projects",
        json={"id": PROJECT, "name": "Shop", "slug": "shop-four"},
        headers=headers,
    )
    gone = await service.delete(f"/agent/v1/projects/{PROJECT}", headers=headers)
    assert gone.status_code == 200 and gone.json()["environments"]
    assert await Project.filter(id=PROJECT).count() == 0
    assert await Environment.filter(project_id=PROJECT).count() == 0
    assert (
        await service.delete(f"/agent/v1/projects/{PROJECT}", headers=headers)
    ).status_code == 404


async def test_metrics_count_projects_errors_and_failed_jobs(service):
    from datetime import UTC, datetime

    headers = await make_key()
    made = await service.post(
        "/agent/v1/projects",
        json={"id": PROJECT, "name": "Shop", "slug": "shop-five"},
        headers=headers,
    )
    env = made.json()["environment"]["key"]
    now = datetime.now(UTC).isoformat()
    for status in (200, 200, 200, 500):
        await RequestLog.create(
            request_id=f"r{status}{now}",
            service="api",
            env=env,
            method="GET",
            path="/x",
            route="/x",
            status=status,
            duration_ms=10,
            started_at=now,
        )
    await JobRun.create(id="job-1", env=env, queue="default", job="SendMail", status="failed")
    await JobRun.create(id="job-2", env=env, queue="default", job="SendMail", status="completed")

    report = (await service.get("/agent/v1/metrics?minutes=30", headers=headers)).json()
    assert report["projects"]["total"] == 1 and report["projects"]["by_status"] == {"ready": 1}
    assert report["traffic"]["requests"] == 4 and report["traffic"]["error_rate"] == 0.25
    assert report["jobs"]["jobs"]["by_status"] == {"failed": 1, "completed": 1}
    assert report["jobs"]["jobs"]["top_failing"] == [{"job": "SendMail", "count": 1}]
    assert report["host"]["cpus"]

    mine = (await service.get(f"/agent/v1/metrics/projects/{PROJECT}", headers=headers)).json()
    assert mine["requests"] == 4 and mine["server_errors"] == 1 and mine["failed_jobs"] == 1

    failing = (await service.get("/agent/v1/metrics/errors", headers=headers)).json()
    assert failing["top_failing_routes"][0]["route"] == "/x"
    prom = await service.get("/agent/v1/metrics/prometheus", headers=headers)
    assert "pawabase_projects 1" in prom.text
    assert (
        await service.get("/agent/v1/metrics/projects/none", headers=headers)
    ).status_code == 404


async def test_generated_credentials_make_a_usable_administrator():
    made = credentials("pawabase_admin")
    assert len(made["PAWABASE_AGENT_SECRET_SEED"]) == 48
    assert "CREATEROLE CREATEDB" in made["sql"] and made["admin_password"] in made["sql"]
    assert credentials("x")["PAWABASE_AGENT_SECRET_SEED"] != made["PAWABASE_AGENT_SECRET_SEED"]
