"""The agent service: keys, project creation and removal, and the metrics, against a real application on SQLite."""

import datetime as dt
import ipaddress
import json
import types

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from sillo.testclient import AsyncTestClient

from pawabase_server.agent.service import keys
from pawabase_server.agent.service.app import create_agent_app
from pawabase_server.agent.service.cli import credentials
from pawabase_server.agent.service.dataplane import DataPlane
from pawabase_server.db.models import (
    AgentKey,
    ApiKey,
    Environment,
    JobRun,
    Project,
    ProjectDatabaseBinding,
    RequestLog,
    UsageCounter,
)
from pawabase_server.infra.storage.manager import StorageManager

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


async def test_usage_reports_this_months_billable_numbers(service):
    from datetime import UTC, datetime

    headers = await make_key()
    made = await service.post(
        "/agent/v1/projects",
        json={"id": PROJECT, "name": "Shop", "slug": "shop-usage"},
        headers=headers,
    )
    assert made.status_code in (200, 201), made.text
    period = datetime.now(UTC).strftime("%Y-%m")
    await UsageCounter.create(project_id=PROJECT, metric="flow_runs", period=period, value=42)
    await UsageCounter.create(project_id=PROJECT, metric="pawabase_emails", period=period, value=7)
    await UsageCounter.create(project_id=PROJECT, metric="storage_bytes", period="", value=12345)
    await UsageCounter.create(
        project_id=PROJECT, metric="flow_runs", period="1999-01", value=999
    )  # another month is not this one

    report = (await service.get("/agent/v1/usage", headers=headers)).json()
    assert report["period"] == period
    row = next(p for p in report["projects"] if p["id"] == PROJECT)
    assert row["flow_runs"] == 42 and row["emails"] == 7 and row["file_bytes"] == 12345
    assert row["requests"] == 0 and row["users"] == 0 and row["realtime_messages"] == 0
    one = (await service.get(f"/agent/v1/usage?project={PROJECT}", headers=headers)).json()
    assert [p["id"] for p in one["projects"]] == [PROJECT]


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


def self_signed(ip: str = "102.209.46.90") -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, ip)])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=30))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address(ip))]), critical=False
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(key, hashes.SHA256())
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def external(tmp_path, endpoint="https://102.209.46.90:9000"):
    return {
        "database_url": f"sqlite://{tmp_path}/dedicated.db",
        "storage": {
            "endpoint": endpoint,
            "bucket": "p-shop-data",
            "access_key": "proj-key",
            "secret_key": "proj-secret-0123456789",
            "ca_cert": self_signed(),
        },
    }


async def test_a_project_with_its_own_data_needs_the_plane_to_allow_it(service, tmp_path):
    headers = await make_key()
    refused = await service.post(
        "/agent/v1/projects",
        json={"id": PROJECT, "name": "Shop", "slug": "shop-ded", "data": external(tmp_path)},
        headers=headers,
    )
    assert refused.status_code == 403 and refused.json()["error"] == "external_data_off"
    assert await Project.filter(id=PROJECT).count() == 0


async def test_a_project_with_its_own_data_is_bound_to_it_sealed_and_nothing_is_made_here(
    service, settings, tmp_path, monkeypatch
):
    settings.agent_allow_external_data = True
    touched = []
    for name in ("create_database", "create_bucket", "drop_database", "drop_bucket"):

        async def spy(self, *args, _name=name, **kwargs):
            touched.append(_name)

        monkeypatch.setattr(DataPlane, name, spy)
    headers = await make_key()
    body = {"id": PROJECT, "name": "Shop", "slug": "shop-ded", "data": external(tmp_path)}
    made = await service.post("/agent/v1/projects", json=body, headers=headers)
    assert made.status_code == 201, made.text
    assert made.json()["ready"] is True and made.json()["storage"] == {
        "bucket": "p-shop-data",
        "external": True,
    }
    project = await Project.get(id=PROJECT)
    storage = project.details["storage"]
    assert (
        project.details["data"] == "external"
        and storage["endpoint"] == "https://102.209.46.90:9000"
    )
    assert (
        "proj-secret-0123456789" not in json.dumps(project.details) and storage["secret_key_sealed"]
    )
    binding = await ProjectDatabaseBinding.get(project_id=PROJECT)
    assert (
        binding.mode == "external"
        and binding.status == "ready"
        and binding.connection_ref.startswith("enc:")
    )
    again = await service.post("/agent/v1/projects", json=body, headers=headers)
    assert again.status_code == 200 and again.json()["created"] is False
    gone = await service.delete(f"/agent/v1/projects/{PROJECT}", headers=headers)
    assert gone.status_code == 200
    assert touched == []  # nothing made on, or removed from, this plane's own data servers


async def test_a_projects_own_storage_must_be_https(service, settings, tmp_path):
    settings.agent_allow_external_data = True
    headers = await make_key()
    refused = await service.post(
        "/agent/v1/projects",
        json={
            "id": PROJECT,
            "name": "Shop",
            "slug": "shop-ded",
            "data": external(tmp_path, endpoint="http://102.209.46.90:9000"),
        },
        headers=headers,
    )
    assert refused.status_code == 400 and "https" in refused.json()["message"]


async def test_storage_uses_the_projects_own_service_and_trusts_only_its_certificate(settings):
    cert = self_signed()
    platform = types.SimpleNamespace(
        settings=settings, resolve_value=lambda state, value: value, deprecated=lambda *a, **k: None
    )
    manager = StorageManager(platform)
    own = {
        "driver": "s3",
        "endpoint": "https://102.209.46.90:9000",
        "bucket": "p-shop-data",
        "region": "us-east-1",
        "access_key": "k",
        "secret_key": "s",
        "path_style": True,
        "public_endpoint": "",
        "prefix": "",
        "ca_cert": cert,
    }
    state = types.SimpleNamespace(
        env_name="shop-development", infra={}, project_storage=own, project_bucket="p-shop-data"
    )
    config = manager._config(state)
    assert (
        config["endpoint"] == "https://102.209.46.90:9000"
        and config["bucket"] == "p-shop-data"
        and config["ca_cert"] == cert
    )
    driver = manager.driver(state, "avatars")
    assert driver.endpoint == "https://102.209.46.90:9000" and driver.bucket == "p-shop-data"
    assert driver.prefix == "shop-development/avatars/"
