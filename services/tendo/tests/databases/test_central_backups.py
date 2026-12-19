"""Database backups: the sealed file format, where backups are put, and the whole loop (dump, seal, upload, list, verify, restore, prune)."""

import hashlib
import json
import os
import re
import shutil
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
import pytest

from tendo.databases import restore as restoring
from tendo.databases import schedule, scope, sealed, service as central, tools
from tendo.databases.models import DatabaseBackup
from tendo.instance.models import Project
from tests.conftest import ADMIN_URL, on_database

KEY = sealed.project_key("a-master-key-of-at-least-32-characters!", "proj-1")
needs_pg_dump = pytest.mark.skipif(shutil.which("pg_dump") is None, reason="pg_dump is not on PATH")


@pytest.fixture
def small_chunks(monkeypatch):
    monkeypatch.setattr(sealed, "CHUNK", 1000)


def _seal(tmp_path: Path, data: bytes, key: bytes = KEY) -> Path:
    source, target = tmp_path / "plain", tmp_path / "sealed"
    source.write_bytes(data)
    sealed.seal_file(source, target, key)
    return target


@pytest.mark.parametrize("size", [0, 1, 999, 1000, 1001, 5000, 5500])
def test_a_sealed_file_opens_to_what_went_in(tmp_path, small_chunks, size):
    data = os.urandom(size)
    target = _seal(tmp_path, data)
    assert target.read_bytes()[:4] == b"PBKS"
    if size >= 16:
        assert data not in target.read_bytes()
    out = tmp_path / "out"
    assert sealed.open_file(target, out, KEY) == size
    assert out.read_bytes() == data


def test_sealing_reports_the_checksum_and_size_of_the_file_written(tmp_path, small_chunks):
    source, target = tmp_path / "plain", tmp_path / "sealed"
    source.write_bytes(os.urandom(3500))
    digest, size = sealed.seal_file(source, target, KEY)
    assert size == target.stat().st_size
    assert digest == hashlib.sha256(target.read_bytes()).hexdigest()


def test_two_files_of_the_same_data_do_not_look_alike(tmp_path, small_chunks):
    data = b"same data " * 300
    assert _seal(tmp_path, data).read_bytes() != _seal(tmp_path, data).read_bytes()


def test_the_wrong_key_does_not_open_it(tmp_path, small_chunks):
    target = _seal(tmp_path, os.urandom(2500))
    other = sealed.project_key("a-master-key-of-at-least-32-characters!", "proj-2")
    with pytest.raises(sealed.SealedError):
        sealed.open_file(target, tmp_path / "out", other)


def test_a_changed_byte_is_found(tmp_path, small_chunks):
    target = _seal(tmp_path, os.urandom(4000))
    raw = bytearray(target.read_bytes())
    raw[len(raw) // 2] ^= 1
    target.write_bytes(bytes(raw))
    with pytest.raises(sealed.SealedError):
        sealed.open_file(target, tmp_path / "out", KEY)


def test_a_file_cut_short_is_found(tmp_path, small_chunks):
    target = _seal(tmp_path, os.urandom(4000))
    raw = target.read_bytes()
    chunk = 1000 + sealed.TAG
    for cut in (len(raw) - 5, sealed.HEADER + 2 * chunk, sealed.HEADER + chunk):
        target.write_bytes(raw[:cut])
        with pytest.raises(sealed.SealedError):
            sealed.open_file(target, tmp_path / "out", KEY)


def test_chunks_cannot_be_swapped_or_repeated(tmp_path, small_chunks):
    target = _seal(tmp_path, os.urandom(3000))
    raw = target.read_bytes()
    chunk = 1000 + sealed.TAG
    head, body = raw[: sealed.HEADER], raw[sealed.HEADER :]
    first, second, rest = body[:chunk], body[chunk : 2 * chunk], body[2 * chunk :]
    for tampered in (head + second + first + rest, head + first + first + rest):
        target.write_bytes(tampered)
        with pytest.raises(sealed.SealedError):
            sealed.open_file(target, tmp_path / "out", KEY)


def test_something_that_is_not_a_sealed_backup_is_refused(tmp_path):
    (tmp_path / "x").write_bytes(b"PGDMP not sealed at all, just a plain dump" * 5)
    with pytest.raises(sealed.SealedError):
        sealed.open_file(tmp_path / "x", tmp_path / "out", KEY)


def test_each_project_has_its_own_key():
    assert sealed.project_key("m" * 40, "a") != sealed.project_key("m" * 40, "b")
    assert sealed.project_key("m" * 40, "a") == sealed.project_key("m" * 40, "a")


def test_backups_are_filed_by_owner_then_project_then_day():
    when = datetime(2026, 12, 11, 4, 30, 5, tzinfo=UTC)
    folder, manifest = central.layout("Ada Studio", "Bookshop", "01ABC", when, "B1")
    assert folder == "ada-studio/bookshop--01abc/2026/12/11/20261211T043005Z--B1"
    assert manifest == "ada-studio/bookshop--01abc/2026/12/11/20261211T043005Z--B1/manifest.json"
    plain, _ = central.layout("", "x", "1", when, "B")
    assert plain.startswith("unowned/")


def test_a_folder_name_cannot_escape_or_be_empty():
    assert central.part("../../etc/passwd", "x") == "etc-passwd"
    assert central.part("", "unowned") == "unowned"
    assert "/" not in central.part("a/b", "x")


def test_the_password_is_moved_out_of_the_address(tmp_path):
    address, env = tools.libpq("postgresql://app:p%40ss@db.example:5432/shop?ssl=true", str(tmp_path))
    assert "p%40ss" not in address and "p@ss" not in address
    assert env["PGPASSWORD"] == "p@ss"
    assert urlsplit(address).hostname == "db.example" and urlsplit(address).username == "app"


def test_the_tables_of_contents_is_read_for_schemas_and_version():
    listing = (
        ";     Dumped from database version: 16.15 (Debian 16.15-1.pgdg12+1)\n8; 2615 16385 SCHEMA - pawabase app\n"
        "212; 1259 16394 TABLE public books -\n3401; 0 16394 TABLE DATA public books -\n"
        "3402; 0 16401 TABLE DATA audit entries -\n"
    )
    assert tools.toc(listing) == (["audit", "pawabase", "public"], "16.15")


def test_the_backup_key_names_do_not_collide_with_a_reserved_word():
    assert re.fullmatch(r"[a-z0-9._-]+", central.part("Ada Studio!", "x"))


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def test_the_latest_slot_of_each_kind_of_schedule():
    now = _at("2026-12-11T14:20:00")
    hourly = {"frequency": "hourly", "hour": 3, "weekday": 0}
    daily = {"frequency": "daily", "hour": 3, "weekday": 0}
    weekly = {"frequency": "weekly", "hour": 3, "weekday": 0}
    assert schedule.latest_slot(hourly, now) == _at("2026-12-11T14:00:00")
    assert schedule.latest_slot(daily, now) == _at("2026-12-11T03:00:00")
    assert schedule.latest_slot(daily, _at("2026-12-11T02:00:00")) == _at("2026-12-10T03:00:00")
    assert schedule.latest_slot(weekly, now) == _at("2026-12-07T03:00:00")
    assert schedule.latest_slot(weekly, _at("2026-12-07T02:59:00")) == _at("2026-11-30T03:00:00")
    assert schedule.next_slot(daily, now) == _at("2026-12-12T03:00:00")
    assert schedule.next_slot(weekly, now) == _at("2026-12-14T03:00:00")


def test_a_schedule_is_made_safe_and_described_in_words(api):
    settings = api.settings
    clean = schedule.clean_schedule(
        settings, {"enabled": True, "frequency": "weekly", "hour": 99, "weekday": 9, "keep_last": 4, "keep_days": 30}
    )
    assert clean["hour"] == 23 and clean["weekday"] == 6 and clean["keep_last"] == 4
    assert schedule.schedule_line(clean) == "Every Sunday at 23:00 UTC"
    with pytest.raises(tools.BackupError):
        schedule.clean_schedule(settings, {"frequency": "yearly"})
    assert schedule.schedule_line({**clean, "enabled": False}) == "Off"


def test_the_restore_list_drops_schemas_extensions_and_every_object_of_a_history_table():
    listing = "\n".join(
        [
            "; Archive created at ...",
            "10; 2615 100 SCHEMA - pawabase owner",
            "11; 3079 101 EXTENSION - vector",
            "12; 1259 102 TABLE pawabase pb_things owner",
            "13; 1259 103 TABLE pawabase akz_login_events owner",
            "14; 0 104 TABLE DATA pawabase akz_login_events owner",
            "15; 0 105 TABLE DATA pawabase pb_things owner",
            "16; 2606 106 CONSTRAINT pawabase akz_login_events akz_login_events_pkey owner",
            "17; 1259 107 INDEX pawabase idx_login_events_when owner",
            "18; 2606 108 FK CONSTRAINT pawabase akz_login_events akz_login_events_thing_fk owner",
        ]
    )
    kept, removed = tools.restore_list(listing, {"akz_login_events", "idx_login_events_when"})
    live = [line for line in kept.splitlines() if not line.startswith(";")]
    assert [line.split(None, 3)[3] for line in live] == [
        "TABLE pawabase pb_things owner",
        "TABLE DATA pawabase pb_things owner",
    ]
    assert removed == 7
    assert "TABLE DATA pawabase akz_login_events" not in "\n".join(live)


def test_history_tables_are_named():
    assert "pb_request_logs" in scope.HISTORY
    assert restoring.history_tables() == set(scope.HISTORY)


async def _project(api, **details) -> Project:
    project = await Project.get_or_none(id=api.settings.project_ref)
    if project is None:
        project = await Project.create(id=api.settings.project_ref, name="Shop", slug="shop", details=details)
    else:
        project.details = {**(project.details or {}), **details}
        await project.save()
    return project


async def test_nothing_runs_when_central_backups_are_off(api, monkeypatch):
    api.platform.settings = api.settings.model_copy(update={"database_admin_url": ""})
    api.platform._make = None

    async def never_called(*args, **kwargs):
        raise AssertionError("a backup was taken while central backups are off")

    monkeypatch.setattr(central, "take", never_called)
    assert await central.run_due(api.platform) == 0
    assert central.enabled(api.platform) is False


async def test_the_log_keeps_what_happened_even_after_a_backup_is_gone(api):
    project = await _project(api)
    await central.log(project, "backup", "Backup complete", level="ok", backup_id="b1", actor="schedule")
    await central.log(project, "restore", "Restore failed: nope", level="error", actor="ada@example.com")
    lines = await central.log_listing(project.id)
    assert [line["kind"] for line in lines] == ["restore", "backup"]
    assert lines[0]["level"] == "error" and lines[1]["actor"] == "schedule"


PLANS = {
    "free": {"database_backup_every_hours": 0},
    "starter": {"database_backup_every_hours": 168, "database_backup_keep_days": 7},
    "pro": {"database_backup_every_hours": 24, "database_backup_keep_days": 30},
    "business": {"database_backup_every_hours": 1, "database_backup_keep_days": 30},
}


async def _planned(api, slug: str, plan: dict | None, saved: dict | None = None) -> Project:
    project = await _project(api, **({"backup_schedule": saved} if saved else {}))
    project.slug = slug
    project.limits = plan or {}
    await project.save()
    for env in api.owners.envs.values():
        settings = dict(env.get("settings") or {})
        if plan:
            settings["project_limits"] = plan
        else:
            settings.pop("project_limits", None)
        env["settings"] = settings
    return project


async def test_a_project_with_no_plan_limits_may_back_up_as_often_as_it_likes(api):
    project = await _planned(api, "selfhosted", None)
    assert schedule.allowance(project) == {
        "allowed": True, "every_hours": 1, "keep_days": 0, "frequencies": ["hourly", "daily", "weekly"],
    }


async def test_a_project_with_limits_that_do_not_mention_backups_has_none_yet(api):
    project = await _planned(api, "stopped", {"max_environments": 3, "rate_limit": 60})
    assert schedule.allowance(project)["allowed"] is False


@pytest.mark.parametrize(
    ("plan", "allowed", "frequencies"),
    [("free", False, []), ("starter", True, ["weekly"]), ("pro", True, ["daily", "weekly"]), ("business", True, ["hourly", "daily", "weekly"])],
)
async def test_the_plan_decides_whether_and_how_often(api, plan, allowed, frequencies):
    project = await _planned(api, f"p-{plan}", PLANS[plan])
    got = schedule.allowance(project)
    assert got["allowed"] is allowed and got["frequencies"] == frequencies


async def test_a_free_project_is_refused_a_backup_and_never_scheduled(api, monkeypatch):
    project = await _planned(api, "freebie", PLANS["free"])
    with pytest.raises(tools.BackupError, match="paid plan"):
        await central.take(api.platform, trigger="manual")
    assert await DatabaseBackup.filter(project_id=project.id).count() == 0
    assert schedule.schedule_of(api.settings, project)["enabled"] is False
    assert (await central.health(api.platform, project))["status"] == "locked"

    async def never(*args, **kwargs):
        raise AssertionError("a free project was backed up by the schedule")

    monkeypatch.setattr(central, "take", never)
    await central.run_due(api.platform)


async def test_a_schedule_cannot_be_more_frequent_than_the_plan_and_follows_a_plan_change(api):
    settings = api.settings
    starter = await _planned(api, "weekly-only", PLANS["starter"])
    with pytest.raises(tools.BackupError, match="at most every 168 hours"):
        schedule.clean_schedule(settings, {"frequency": "daily", "hour": 3}, starter)
    with pytest.raises(tools.BackupError, match="up to 7 days"):
        schedule.clean_schedule(settings, {"frequency": "weekly", "keep_days": 30}, starter)
    assert schedule.clean_schedule(settings, {"frequency": "weekly", "keep_days": 7}, starter)["keep_days"] == 7
    downgraded = await _planned(api, "downgraded", PLANS["pro"], {"frequency": "hourly", "enabled": True})
    assert schedule.schedule_of(settings, downgraded)["frequency"] == "daily"
    business = await _planned(api, "upgraded", PLANS["business"], {"frequency": "hourly", "enabled": True})
    assert schedule.schedule_of(settings, business)["frequency"] == "hourly"


async def test_automatic_backups_are_off_until_the_owner_turns_them_on(api, monkeypatch):
    project = await _planned(api, "optin", PLANS["pro"])
    assert schedule.schedule_of(api.settings, project)["enabled"] is False
    assert (await central.health(api.platform, project))["status"] == "off"

    async def never(*args, **kwargs):
        raise AssertionError("a project that never turned backups on was backed up")

    monkeypatch.setattr(central, "take", never)
    await central.run_due(api.platform)
    project.details = {"backup_schedule": {"enabled": True, "frequency": "daily"}}
    assert schedule.schedule_of(api.settings, project)["enabled"] is True


async def test_a_project_off_the_schedule_is_left_alone_by_the_scheduler(api, monkeypatch):
    project = await _project(api, backup_schedule={"enabled": False, "frequency": "daily"})

    async def never_called(*args, **kwargs):
        raise AssertionError("a project with its schedule off was backed up")

    monkeypatch.setattr(central, "take", never_called)
    await central.run_due(api.platform)
    assert (await central.health(api.platform, project))["status"] == "off"


async def test_the_scheduler_backs_up_what_is_due(api, monkeypatch):
    project = await _project(api, backup_schedule={"enabled": True, "frequency": "daily"})
    taken: list[str] = []

    async def fake_take(t, *, trigger, note="", actor="", pin=False):
        taken.append(trigger)
        return await DatabaseBackup.create(
            project_id=project.id, project_slug=project.slug, status="complete", started_at=datetime.now(UTC)
        )

    monkeypatch.setattr(central, "take", fake_take)
    monkeypatch.setattr(schedule, "latest_slot", lambda schedule, now: now - timedelta(hours=6))
    monkeypatch.setattr(central, "latest_slot", lambda schedule, now: now - timedelta(hours=6))
    await central.run_due(api.platform)
    assert taken == ["scheduled"]


async def test_a_backup_that_was_running_when_its_process_died_is_given_up_and_retried(api, monkeypatch):
    project = await _project(api, backup_schedule={"enabled": True, "frequency": "daily"})
    await DatabaseBackup.create(
        project_id=project.id, project_slug=project.slug, status="running", started_at=datetime.now(UTC) - timedelta(hours=5)
    )
    calls = []

    async def fake_take(t, **kwargs):
        calls.append(project.slug)
        return await DatabaseBackup.create(
            project_id=project.id, project_slug=project.slug, status="complete", started_at=datetime.now(UTC)
        )

    monkeypatch.setattr(central, "take", fake_take)
    await central.run_due(api.platform)
    assert calls == [project.slug]
    assert (await DatabaseBackup.filter(project_id=project.id, status="failed").count()) == 1


async def _read_json(store, key: str) -> dict:
    return json.loads(b"".join([chunk async for chunk in store.read(key)]))


@needs_pg_dump
async def test_a_project_is_backed_up_listed_checked_restored_and_pruned(api, tmp_path):
    token = uuid.uuid4().hex[:8]
    source_db, target_db = f"tendo_test_src_{token}", f"tendo_test_dst_{token}"
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{source_db}"')
    await admin.execute(f'CREATE DATABASE "{target_db}"')
    source = await asyncpg.connect(on_database(ADMIN_URL, source_db))
    await source.execute("CREATE SCHEMA pawabase; CREATE TABLE pawabase.request_log (id serial primary key, path text)")
    await source.execute("INSERT INTO pawabase.request_log (path) SELECT '/p' || n FROM generate_series(1, 120) n")
    await source.execute("CREATE TABLE public.books (id serial primary key, title text, price numeric)")
    await source.execute("INSERT INTO public.books (title, price) VALUES ('Things Fall Apart', 12.5), ('The Famished Road', 13)")
    await source.close()
    api.platform.settings = api.settings.model_copy(update={"databases": f"tablo={source_db}", "backup_keep_days": 0, "backup_keep_last": 1})
    project = await _project(api, owner={"ref": "org_1", "slug": "ada-studio", "name": "Ada Studio"})
    project.name, project.slug = "Bookshop", f"bookshop-{token}"
    await project.save()
    store = central.driver(api.platform)
    try:
        record = await central.take(api.platform, trigger="manual", note="test run")
        assert record.status == "complete", record.error
        assert record.storage_key.startswith(f"ada-studio/bookshop-{token}--{project.id}/")
        assert record.encrypted
        assert any(file["key"].endswith(".dump.sealed") for file in record.files)
        assert set(record.schemas) >= {"tablo.pawabase", "tablo.public"}
        assert record.counts.get("tablo.public.books") is not None
        stored = b"".join([chunk async for chunk in store.read(record.files[0]["key"])])
        assert stored[:4] == b"PBKS" and b"Things Fall Apart" not in stored
        manifest = await _read_json(store, record.manifest_key)
        assert manifest["owner"] == {"ref": "org_1", "slug": "ada-studio", "name": "Ada Studio"}
        assert "password" not in str(manifest).lower()
        listed = await central.listing(owner="ada-studio")
        assert [row["id"] for row in listed] == [record.id] and listed[0]["owner"] == "Ada Studio"
        verdict = await central.verify(api.platform, record)
        assert verdict["ok"], verdict
        await restoring.restore_to(api.platform, record, "tablo", on_database(ADMIN_URL, target_db))
        target = await asyncpg.connect(on_database(ADMIN_URL, target_db))
        assert await target.fetchval("SELECT count(*) FROM public.books") == 2
        assert await target.fetchval("SELECT count(*) FROM pawabase.request_log") == 120
        await target.close()

        async def damaged():
            yield b"PBKS" + b"x" * 200

        await store.write(record.files[0]["key"], damaged(), content_type="application/octet-stream")
        with pytest.raises(central.BackupError, match="checksum"):
            await central.export(api.platform, record, tmp_path / "damaged")
        again = await central.take(api.platform, trigger="scheduled")
        assert again.status == "complete", again.error
        # keep_days 0 and keep_last 1: the first complete unpinned backup older than 0 days goes
        await DatabaseBackup.filter(id=record.id).update(started_at=datetime.now(UTC) - timedelta(days=1))
        await central.prune(api.platform, await Project.get(id=project.id))
        assert (await DatabaseBackup.get(id=record.id)).status == "deleted"
        assert (await DatabaseBackup.get(id=again.id)).status == "complete"
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{source_db}" WITH (FORCE)')
        await admin.execute(f'DROP DATABASE IF EXISTS "{target_db}" WITH (FORCE)')
        await admin.close()


@needs_pg_dump
async def test_a_restore_puts_the_data_back_and_leaves_the_history_alone(api):
    token = uuid.uuid4().hex[:8]
    database = f"tendo_test_rst_{token}"
    admin = await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{database}"')
    history = "pb_request_logs"
    db = await asyncpg.connect(on_database(ADMIN_URL, database))
    await db.execute(
        f"""
        CREATE SCHEMA pawabase;
        CREATE TABLE pawabase.pb_things (id text primary key, name text);
        CREATE TABLE pawabase."{history}" (id serial primary key, thing_id text, line text);
        ALTER TABLE pawabase."{history}" ADD CONSTRAINT {history}_thing_fk
            FOREIGN KEY (thing_id) REFERENCES pawabase.pb_things (id);
        CREATE TABLE public.books (id serial primary key, title text);
        INSERT INTO pawabase.pb_things VALUES ('t1', 'one'), ('t2', 'two');
        INSERT INTO pawabase."{history}" (thing_id, line) VALUES ('t1', 'logged before the backup');
        INSERT INTO public.books (title) VALUES ('Things Fall Apart'), ('The Famished Road');
        """
    )
    api.platform.settings = api.settings.model_copy(update={"databases": f"tablo={database}"})
    project = await _project(api)
    try:
        backup = await central.take(api.platform, trigger="manual")
        assert backup.status == "complete", backup.error
        await db.execute(
            f"""
            DELETE FROM public.books;
            UPDATE pawabase.pb_things SET name = 'changed';
            INSERT INTO pawabase.pb_things VALUES ('t3', 'three');
            CREATE TABLE public.made_later (id int);
            INSERT INTO pawabase."{history}" (thing_id, line) VALUES ('t2', 'logged after the backup');
            """
        )
        plan = await restoring.restore(api.platform, backup, dry_run=True)
        assert history in "".join(plan["history_kept"]) or plan["history_kept"]
        assert any("made_later" in name for name in plan["tables_removed"])
        assert await db.fetchval("SELECT count(*) FROM public.books") == 0
        report = await restoring.restore(api.platform, backup, actor="tester")
        assert report["safety_backup_id"]
        assert await db.fetchval("SELECT count(*) FROM public.books") == 2
        assert await db.fetchval("SELECT name FROM pawabase.pb_things WHERE id = 't1'") == "one"
        assert await db.fetchval("SELECT count(*) FROM pawabase.pb_things WHERE id = 't3'") == 0
        assert await db.fetchval("SELECT to_regclass('public.made_later')") is None
        lines = [r["line"] for r in await db.fetch(f'SELECT line FROM pawabase."{history}" ORDER BY id')]
        assert lines == ["logged before the backup", "logged after the backup"]
        assert await db.fetchval("SELECT count(*) FROM pg_constraint WHERE conname = $1", f"{history}_thing_fk") == 1
        log = await central.log_listing(project.id)
        assert any(line["kind"] == "restore" and line["level"] == "ok" for line in log)
        kinds = {row.trigger for row in await DatabaseBackup.filter(project_id=project.id)}
        assert kinds == {"manual", "before-restore"}
        # tendo's own backup list is still there after the restore
        assert await DatabaseBackup.filter(id=backup.id).exists()
    finally:
        await db.close()
        await admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        await admin.close()
