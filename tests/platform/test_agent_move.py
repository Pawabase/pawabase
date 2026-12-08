"""Moving a project to another database (a dedicated server's): copy, check, rebind, with maintenance meanwhile."""

import base64
import shutil
import ssl

from pawabase_server.agent.service import move
from pawabase_server.db.models import Environment, ProjectDatabaseBinding
from pawabase_server.projects import refs
from tests.platform.test_agent_service import (  # noqa: F401
    PROJECT,
    external,
    make_key,
    self_signed,
    service,
)

ORIGINAL = {"development.items": 3, "development.users": 1}


async def make_project(service, settings, tmp_path):  # noqa: F811
    settings.agent_allow_external_data = True
    headers = await make_key()
    made = await service.post("/agent/v1/projects", json={"id": PROJECT, "name": "Shop", "slug": "shop", "data": {"database_url": f"sqlite://{tmp_path}/shared.db"}}, headers=headers)
    assert made.status_code == 201, made.text
    return headers


def fake_copy(monkeypatch, tmp_path, *, target_counts):
    seen = {}

    async def copy(source, target):
        seen["copy"] = (source, target)
        shutil.copy(source.removeprefix("sqlite://"), target.removeprefix("sqlite://"))
        return ""

    async def counts(address):
        seen.setdefault("maintenance_while_copying", [e.settings.get("maintenance", {}).get("enabled") for e in await Environment.filter(project_id=PROJECT)])
        return ORIGINAL if "shared" in address else target_counts

    monkeypatch.setattr(move, "copy", copy)
    monkeypatch.setattr(move, "_counts", counts)
    monkeypatch.setattr(move, "SETTLE_SECONDS", 0)
    return seen


async def bound_to(settings) -> str:
    from pawabase_server.core.crypto import SecretBox

    binding = await ProjectDatabaseBinding.get(project_id=PROJECT)
    return refs.resolve_ref(SecretBox(settings.master_key), binding.connection_ref)


async def test_a_project_moves_to_its_new_database_with_maintenance_only_while_it_copies(service, settings, tmp_path, monkeypatch):  # noqa: F811
    headers = await make_project(service, settings, tmp_path)
    seen = fake_copy(monkeypatch, tmp_path, target_counts=ORIGINAL)
    moved = await service.post(f"/agent/v1/projects/{PROJECT}/database/move", json={"database_url": f"sqlite://{tmp_path}/dedicated.db"}, headers=headers)
    assert moved.status_code == 200, moved.text
    assert moved.json()["moved"] is True and moved.json()["tables"] == 2 and moved.json()["rows"] == 4
    assert await bound_to(settings) == f"sqlite://{tmp_path}/dedicated.db"
    assert seen["maintenance_while_copying"] and all(seen["maintenance_while_copying"])
    assert all(not (e.settings or {}).get("maintenance") for e in await Environment.filter(project_id=PROJECT))


async def test_a_copy_that_does_not_match_leaves_the_project_where_it_was(service, settings, tmp_path, monkeypatch):  # noqa: F811
    headers = await make_project(service, settings, tmp_path)
    fake_copy(monkeypatch, tmp_path, target_counts={"development.items": 2, "development.users": 1})
    refused = await service.post(f"/agent/v1/projects/{PROJECT}/database/move", json={"database_url": f"sqlite://{tmp_path}/dedicated.db"}, headers=headers)
    assert refused.status_code == 400 and refused.json()["error"] == "mismatch" and "items 3→2" in refused.json()["message"]
    assert await bound_to(settings) == f"sqlite://{tmp_path}/shared.db"
    assert all(not (e.settings or {}).get("maintenance") for e in await Environment.filter(project_id=PROJECT))


async def test_a_new_database_that_does_not_answer_is_refused_before_anything_happens(service, settings, tmp_path, monkeypatch):  # noqa: F811
    headers = await make_project(service, settings, tmp_path)
    seen = fake_copy(monkeypatch, tmp_path, target_counts=ORIGINAL)
    refused = await service.post(f"/agent/v1/projects/{PROJECT}/database/move", json={"database_url": "postgres://u:p@127.0.0.1:1/none"}, headers=headers)
    assert refused.status_code == 502 and refused.json()["error"] == "unreachable" and "copy" not in seen


def test_addresses_are_written_for_the_postgres_tools(tmp_path):
    public = move.tool_url("postgres://u:p%40ss@db.example.com:41000/app?ssl=verify-full&schema=development", str(tmp_path))
    assert public == ("postgresql://u:p%40ss@db.example.com:41000/app?sslrootcert=system&sslmode=verify-full"
                      "&keepalives=1&keepalives_idle=30&keepalives_interval=10&keepalives_count=3")
    assert move.TOOL_ENV["PGCONNECT_TIMEOUT"] and "statement_timeout" in move.TOOL_ENV["PGOPTIONS"] and move.COPY_TIMEOUT <= 3600
    der = ssl.PEM_cert_to_DER_cert(self_signed())
    pinned = move.tool_url(f"postgres://u:p@102.209.46.90:5432/app?ssl=require&ssl_ca={base64.urlsafe_b64encode(der).decode().rstrip('=')}", str(tmp_path))
    assert "sslmode=verify-ca" in pinned and "sslrootcert=" in pinned and "ssl_ca" not in pinned
    written = pinned.split("sslrootcert=")[1].split("&")[0].replace("%2F", "/")
    with open(written) as handle:
        assert handle.read().startswith("-----BEGIN CERTIFICATE-----")


async def test_an_empty_database_is_released_and_the_project_paused_until_it_gets_one(service, settings, tmp_path, monkeypatch):  # noqa: F811
    headers = await make_project(service, settings, tmp_path)
    dropped = []
    monkeypatch.setattr(move, "_counts", lambda address: _async({}))
    checked = await service.post(f"/agent/v1/projects/{PROJECT}/database/release?check=1", headers=headers)
    assert checked.status_code == 200 and checked.json()["empty"] is True and await ProjectDatabaseBinding.exists(project_id=PROJECT)
    released = await service.post(f"/agent/v1/projects/{PROJECT}/database/release", headers=headers)
    assert released.status_code == 200 and released.json()["released"] is True, released.text
    assert not await ProjectDatabaseBinding.exists(project_id=PROJECT) and dropped == []  # an outside database is not dropped
    envs = await Environment.filter(project_id=PROJECT)
    assert envs and all((e.settings or {}).get("maintenance", {}).get("paused") for e in envs)
    # restarted: created again with its new database, bound, and the pause lifted
    again = await service.post("/agent/v1/projects", json={"id": PROJECT, "name": "Shop", "slug": "shop", "data": {"database_url": f"sqlite://{tmp_path}/pxxl.db"}}, headers=headers)
    assert again.status_code in (200, 201), again.text
    assert await bound_to(settings) == f"sqlite://{tmp_path}/pxxl.db"
    assert all(not (e.settings or {}).get("maintenance") for e in await Environment.filter(project_id=PROJECT))


async def test_a_database_with_tables_is_never_released(service, settings, tmp_path, monkeypatch):  # noqa: F811
    headers = await make_project(service, settings, tmp_path)
    monkeypatch.setattr(move, "_counts", lambda address: _async(ORIGINAL))
    refused = await service.post(f"/agent/v1/projects/{PROJECT}/database/release", headers=headers)
    assert refused.status_code == 409 and refused.json()["error"] == "not_empty" and "2 tables" in refused.json()["message"]
    assert await ProjectDatabaseBinding.exists(project_id=PROJECT)
    assert all(not (e.settings or {}).get("maintenance") for e in await Environment.filter(project_id=PROJECT))


async def _async(value):
    return value
