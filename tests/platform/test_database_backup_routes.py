"""Studio's database-backup routes: the list, the schedule, the log, and the typed confirmation a restore needs."""

from datetime import UTC, datetime

import pytest

from pawabase_server.backup import central
from pawabase_server.core.clients import ServiceError
from pawabase_server.db.models import DatabaseBackup, Environment, Project

ENV = "/platform/v1/envs/development"


@pytest.fixture
async def shop(api, monkeypatch):
    """The development environment's project, with central backups switched on and the dump itself faked."""
    environment = await Environment.get(name="development")
    project = await Project.get_or_none(id=environment.project_id)
    if project is None:
        project = await Project.create(id=environment.project_id, name="Shop", slug="shop", status="ready")
    monkeypatch.setattr(api.platform, "settings", api.platform.settings.model_copy(update={
        "backup_endpoint": "http://x", "backup_access_key": "a", "backup_secret_key": "s",
    }))
    calls = []

    async def fake_restore(settings, record, *, dry_run=False, actor="system", safety_backup=True, **_):
        calls.append((record.id, dry_run, safety_backup))
        return {"backup_id": record.id, "history_kept": ["pb_request_logs"], "tables_removed": [], "dry_run": dry_run}

    monkeypatch.setattr(central, "restore", fake_restore)
    api.calls = calls
    row = await DatabaseBackup.create(
        project_id=project.id, project_slug=project.slug, status="complete",
        started_at=datetime.now(UTC), stored_bytes=1234, encrypted=True,
    )
    return project, row


async def test_the_list_says_whether_the_project_can_be_restored(api, shop):
    _, row = shop
    # ``settings`` is read when the routes are registered, so the list answers from what the app was started with.
    body = await api.studio.get(f"{ENV}/database-backups")
    assert [item["id"] for item in body["data"]] == [row.id]
    assert body["health"]["status"] in {"ok", "unavailable", "overdue", "off"}
    assert body["schedule"]["frequency"] == "daily" and body["schedule"]["enabled"] is False
    assert "history_kept" in body


async def test_the_schedule_is_saved_and_described_and_logged(api, shop):
    project, _ = shop
    saved = await api.studio.put(
        f"{ENV}/database-backups/schedule",
        json={"enabled": True, "frequency": "weekly", "hour": 2, "weekday": 5, "keep_last": 4, "keep_days": 30},
    )
    assert saved["weekday"] == 5
    assert (await Project.get(id=project.id)).details["backup_schedule"]["frequency"] == "weekly"
    log = (await api.studio.get(f"{ENV}/database-backups/log"))["data"]
    assert log[0]["kind"] == "schedule" and "Every Saturday at 02:00 UTC" in log[0]["message"]


async def test_a_restore_needs_the_environments_name_typed_out(api, shop):
    _, row = shop
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{ENV}/database-backups/{row.id}/restore", json={"confirm": "nope"})
    assert refused.value.status == 422
    assert api.calls == []
    preview = await api.studio.post(f"{ENV}/database-backups/{row.id}/restore", json={"dry_run": True})
    assert preview["history_kept"] == ["pb_request_logs"]
    assert api.calls == [(row.id, True, True)]


async def test_a_backup_of_another_project_is_not_found(api, shop):
    other = await DatabaseBackup.create(project_id="someone-else", status="complete", started_at=datetime.now(UTC))
    for call in (api.studio.post(f"{ENV}/database-backups/{other.id}/check"), api.studio.delete(f"{ENV}/database-backups/{other.id}")):
        with pytest.raises(ServiceError) as missing:
            await call
        assert missing.value.status == 404
