"""Central database backups: the sealed file format, where backups are put, and the whole loop (dump, seal, upload, list, verify, restore,
prune) against a real Postgres and S3 when the machine has them.

The loop test needs ``PAWABASE_TEST_POSTGRES_URL`` (an admin address, e.g. ``postgresql://user:pass@localhost:5432/postgres``) and
``PAWABASE_TEST_S3_ENDPOINT``, ``_ACCESS_KEY`` and ``_SECRET_KEY`` (e.g. the dev MinIO on localhost:9000); without them it is skipped.
"""

import hashlib
import json
import os
import re
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
from tortoise import Tortoise
from tortoise.models import Model

import pawabase_server.db.models as module
from pawabase_server.backup import central, scope, sealed
from pawabase_server.db import tenancy
from pawabase_server.db.models import DatabaseBackup, Project, ProjectDatabaseBinding
from pawabase_server.projects.manager import ProjectManager

KEY = sealed.project_key("a-master-key-of-at-least-32-characters!", "proj-1")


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
    if size >= 16:  # a few random bytes can turn up in anything by chance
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
    key, manifest = central.layout("Ada Studio", "Bookshop", "01ABC", when, "B1", is_sealed=True)
    assert key == "ada-studio/bookshop--01abc/2026/12/11/20261211T043005Z--B1.dump.sealed"
    assert manifest == "ada-studio/bookshop--01abc/2026/12/11/20261211T043005Z--B1.manifest.json"
    plain, _ = central.layout("", "x", "1", when, "B", is_sealed=False)
    assert plain.startswith("unowned/") and plain.endswith(".dump")


def test_a_folder_name_cannot_escape_or_be_empty():
    assert central.part("../../etc/passwd", "x") == "etc-passwd"
    assert central.part("", "unowned") == "unowned"
    assert "/" not in central.part("a/b", "x")


def test_the_password_is_moved_out_of_the_address(tmp_path):
    address, env = central.libpq(
        "postgresql://app:p%40ss@db.example:5432/shop?ssl=true", str(tmp_path)
    )
    assert "p%40ss" not in address and "p@ss" not in address
    assert env["PGPASSWORD"] == "p@ss"
    assert urlsplit(address).hostname == "db.example" and urlsplit(address).username == "app"


def test_the_tables_of_contents_is_read_for_schemas_and_version():
    listing = (
        ";     Dumped from database version: 16.15 (Debian 16.15-1.pgdg12+1)\n8; 2615 16385 SCHEMA - pawabase app\n"
        "212; 1259 16394 TABLE public books -\n3401; 0 16394 TABLE DATA public books -\n"
        "3402; 0 16401 TABLE DATA audit entries -\n"
    )
    assert central._toc(listing) == (["audit", "pawabase", "public"], "16.15")


# ── the whole loop, against a real Postgres and S3 ──────────────────────

ADMIN = os.environ.get("PAWABASE_TEST_POSTGRES_URL", "")
S3 = {
    k: os.environ.get(f"PAWABASE_TEST_S3_{k.upper()}", "")
    for k in ("endpoint", "access_key", "secret_key")
}
needs_services = pytest.mark.skipif(
    not (ADMIN and all(S3.values())),
    reason="needs PAWABASE_TEST_POSTGRES_URL and PAWABASE_TEST_S3_*",
)


def _on(url: str, database: str) -> str:
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, f"/{database}", "", ""))


@needs_services
async def test_a_project_is_backed_up_listed_checked_restored_and_pruned(
    api, monkeypatch, tmp_path
):
    token = uuid.uuid4().hex[:8]
    source_db, target_db = f"pbk_src_{token}", f"pbk_dst_{token}"
    admin = await asyncpg.connect(
        _on(ADMIN, "postgres").replace("postgresql+asyncpg", "postgresql")
    )
    await admin.execute(f'CREATE DATABASE "{source_db}"')
    await admin.execute(f'CREATE DATABASE "{target_db}"')
    source = await asyncpg.connect(_on(ADMIN, source_db))
    await source.execute(
        "CREATE SCHEMA pawabase; CREATE TABLE pawabase.request_log (id serial primary key, path text)"
    )
    await source.execute(
        "INSERT INTO pawabase.request_log (path) SELECT '/p' || n FROM generate_series(1, 120) n"
    )
    await source.execute(
        "CREATE TABLE public.books (id serial primary key, title text, price numeric)"
    )
    await source.execute(
        "INSERT INTO public.books (title, price) VALUES ('Things Fall Apart', 12.5), ('The Famished Road', 13)"
    )
    await source.close()

    monkeypatch.setenv("PBK_SOURCE_URL", _on(ADMIN, source_db))
    settings = api.settings.model_copy(
        update={
            "backup_endpoint": S3["endpoint"],
            "backup_access_key": S3["access_key"],
            "backup_secret_key": S3["secret_key"],
            "backup_bucket": f"pbk-test-{token}",
            "backup_keep_days": 0,
            "backup_keep_last": 1,
            "backup_encrypt": True,
        }
    )
    project = await Project.create(
        id=f"pbk-{token}",
        name="Bookshop",
        slug=f"bookshop-{token}",
        status="ready",
        details={"owner": {"ref": "org_1", "slug": "ada-studio", "name": "Ada Studio"}},
    )
    await ProjectDatabaseBinding.create(
        project=project,
        provider="postgres",
        mode="external",
        connection_ref="env:PBK_SOURCE_URL",
        status="ready",
    )
    manager = ProjectManager(settings)
    store = central.driver(settings)
    try:
        record = await central.take(
            settings, project, trigger="manual", note="test run", manager=manager
        )
        assert record.status == "complete", record.error
        assert record.storage_key.startswith(f"ada-studio/bookshop-{token}--pbk-{token}/")
        assert record.storage_key.endswith(".dump.sealed") and record.encrypted
        assert set(record.schemas) >= {"pawabase", "public"}
        assert record.counts.get("public.books") is not None

        # What is in the bucket: a sealed file nobody can read, and a manifest anybody can.
        stored = b"".join([chunk async for chunk in store.read(record.storage_key)])
        assert stored[:4] == b"PBKS" and b"Things Fall Apart" not in stored
        manifest = await _read_json(store, record.manifest_key)
        assert manifest["owner"] == {"ref": "org_1", "slug": "ada-studio", "name": "Ada Studio"}
        assert (
            manifest["project"]["slug"] == f"bookshop-{token}"
            and manifest["sha256"] == record.sha256
        )
        assert "password" not in str(manifest).lower()

        listed = await central.listing(owner="ada-studio")
        assert [row["id"] for row in listed] == [record.id] and listed[0]["owner"] == "Ada Studio"

        verdict = await central.verify(settings, record)
        assert verdict["ok"], verdict
        assert (await DatabaseBackup.get(id=record.id)).verify_status == "ok"

        # Restoring it into another database brings back everything, schemas included.
        await central.restore_to(settings, record, _on(ADMIN, target_db))
        target = await asyncpg.connect(_on(ADMIN, target_db))
        assert await target.fetchval("SELECT count(*) FROM public.books") == 2
        assert await target.fetchval("SELECT count(*) FROM pawabase.request_log") == 120
        await target.close()

        # Damage in the bucket is found, not restored.
        await store.write(
            record.storage_key,
            _chunks(b"PBKS" + b"x" * 200),
            content_type="application/octet-stream",
        )
        with pytest.raises(central.BackupError, match="checksum"):
            await central.export(settings, record, tmp_path / "damaged.dump")

        # Retention: a second backup makes the first (older than 0 days, beyond the newest 1) go.
        again = await central.take(settings, project, trigger="scheduled", manager=manager)
        assert again.status == "complete", again.error
        assert (await DatabaseBackup.get(id=record.id)).status == "deleted"
        assert (await DatabaseBackup.get(id=again.id)).status == "complete"
        with pytest.raises(Exception):  # noqa: B017, PT011 - the object is gone; how the driver says so does not matter
            await store.stat(record.storage_key)
    finally:
        for row in await DatabaseBackup.filter(project_id=project.id):
            for key in (row.storage_key, row.manifest_key):
                if key:
                    await store.delete(key)
        await store.close()
        for name in (source_db, target_db):
            await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


async def _chunks(data: bytes):
    yield data


async def _read_json(store, key: str) -> dict:
    return json.loads(b"".join([chunk async for chunk in store.read(key)]))


def test_the_backup_key_names_do_not_collide_with_a_reserved_word():
    assert re.fullmatch(r"[a-z0-9._-]+", central.part("Ada Studio!", "x"))


# ── which projects the scheduler backs up ───────────────────────────────


async def _project(slug: str, *, status: str = "ready", bound: bool = True) -> Project:
    project = await Project.create(
        id=f"sch-{slug}",
        name=slug,
        slug=slug,
        status=status,
        details={"backup_schedule": {"enabled": True, "frequency": "daily"}},
    )
    if bound:
        await ProjectDatabaseBinding.create(
            project=project,
            provider="postgres",
            mode="external",
            connection_ref="env:X",
            status="ready",
        )
    return project


async def _backup(project: Project, *, hours_ago: float, status: str = "complete") -> None:
    await DatabaseBackup.create(
        project_id=project.id,
        project_slug=project.slug,
        status=status,
        started_at=datetime.now(UTC) - timedelta(hours=hours_ago),
    )


async def test_the_scheduler_backs_up_what_is_due_oldest_first_and_no_more_than_the_limit(
    api, monkeypatch
):
    settings = api.settings.model_copy(
        update={
            "backup_endpoint": "http://x",
            "backup_access_key": "a",
            "backup_secret_key": "s",
            "backup_interval_hours": 24,
        }
    )
    await _project("never")
    old = await _project("old")
    await _backup(old, hours_ago=30)
    await _backup(await _project("fresh"), hours_ago=2)  # newer than the slot: not due
    await _backup(await _project("running"), hours_ago=1, status="running")
    failed_long_ago = await _project("failedlongago")
    await _backup(failed_long_ago, hours_ago=3, status="failed")
    await _backup(await _project("failedjustnow"), hours_ago=0.3, status="failed")
    await _project("pending", status="pending")
    await _project("nodatabase", bound=False)

    taken: list[tuple[str, str]] = []

    async def fake_take(settings, project, *, trigger, note="", manager=None, actor=""):
        taken.append((project.slug, trigger))
        return await DatabaseBackup.create(
            project_id=project.id,
            project_slug=project.slug,
            status="complete",
            started_at=datetime.now(UTC),
        )

    monkeypatch.setattr(central, "take", fake_take)
    # The schedule's latest slot is 6 hours ago, whatever the time of day the test runs at.
    monkeypatch.setattr(central, "latest_slot", lambda schedule, now: now - timedelta(hours=6))
    await central.run_due(settings, limit=10)
    # Never backed up first, then the oldest backup, then the failure retried; nothing recent, running, pending or unbound.
    assert [slug for slug, _ in taken] == ["never", "old", "failedlongago"]
    assert {trigger for _, trigger in taken} == {"scheduled"}

    taken.clear()
    for row in await DatabaseBackup.all():
        row.started_at = datetime.now(UTC) - timedelta(hours=40)
        row.status = "complete"
        await row.save()
    await central.run_due(settings, limit=2)
    assert len(taken) == 2  # a couple at a time, so a storm of dumps never starts at once


async def test_a_backup_that_was_running_when_its_process_died_is_given_up_and_retried(
    api, monkeypatch
):
    settings = api.settings.model_copy(
        update={"backup_endpoint": "http://x", "backup_access_key": "a", "backup_secret_key": "s"}
    )
    project = await _project("stuck")
    await _backup(project, hours_ago=5, status="running")
    calls = []

    async def fake_take(settings, project, **kwargs):
        calls.append(project.slug)
        return await DatabaseBackup.create(
            project_id=project.id,
            project_slug=project.slug,
            status="complete",
            started_at=datetime.now(UTC),
        )

    monkeypatch.setattr(central, "take", fake_take)
    await central.run_due(settings)
    assert calls == ["stuck"]
    assert (await DatabaseBackup.filter(project_id=project.id, status="failed").count()) == 1


async def test_nothing_runs_when_central_backups_are_off(api, monkeypatch):
    await _project("quiet")

    async def never_called(*args, **kwargs):
        raise AssertionError("a backup was taken while central backups are off")

    monkeypatch.setattr(central, "take", never_called)
    assert await central.run_due(api.settings) == 0
    assert central.enabled(api.settings) is False


# ── what a restore rewinds and what it leaves alone ─────────────────────


def _models():
    Tortoise.init_models(["pawabase_server.db.models"], "models")
    found = {
        value.__name__: value
        for value in vars(module).values()
        if isinstance(value, type)
        and issubclass(value, Model)
        and value is not Model
        and value.__module__.startswith("pawabase_server.db.models")
    }
    return found, tenancy.REGISTRY_MODELS


def test_every_history_table_is_a_real_table_in_a_project_database():
    models, registry = _models()
    assert set(models) >= scope.HISTORY, sorted(scope.HISTORY - set(models))
    assert not scope.HISTORY & registry, (
        "registry models live outside the project's database, so a restore never reaches them"
    )


def test_history_does_not_link_to_state_except_the_links_still_to_be_removed():
    models, _ = _models()
    links = set()
    for name in scope.HISTORY:
        for field, spec in models[name]._meta.fields_map.items():
            target = getattr(spec, "related_model", None)
            if (
                target is not None
                and "ForeignKey" in str(type(spec).__mro__)
                and target.__name__ not in scope.HISTORY
            ):
                links.add((name, field, target.__name__))
    assert links <= scope.LINKS_TO_REMOVE, (
        f"a history table now links to a state table: {sorted(links - scope.LINKS_TO_REMOVE)}"
    )


def test_state_never_links_to_history():
    models, _ = _models()
    for name, model in models.items():
        if name in scope.HISTORY:
            continue
        for field, spec in model._meta.fields_map.items():
            target = getattr(spec, "related_model", None)
            if target is not None and "ForeignKey" in str(type(spec).__mro__):
                assert target.__name__ not in scope.HISTORY, (
                    f"{name}.{field} links to history table {target.__name__}"
                )


# ── when backups run ────────────────────────────────────────────────────


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def test_the_latest_slot_of_each_kind_of_schedule():
    now = _at("2026-12-11T14:20:00")  # a Friday
    hourly = {"frequency": "hourly", "hour": 3, "weekday": 0}
    daily = {"frequency": "daily", "hour": 3, "weekday": 0}
    weekly = {"frequency": "weekly", "hour": 3, "weekday": 0}  # Mondays
    assert central.latest_slot(hourly, now) == _at("2026-12-11T14:00:00")
    assert central.latest_slot(daily, now) == _at("2026-12-11T03:00:00")
    assert central.latest_slot(daily, _at("2026-12-11T02:00:00")) == _at("2026-12-10T03:00:00")
    assert central.latest_slot(weekly, now) == _at("2026-12-07T03:00:00")
    assert central.latest_slot(weekly, _at("2026-12-07T02:59:00")) == _at("2026-11-30T03:00:00")
    assert central.next_slot(daily, now) == _at("2026-12-12T03:00:00")
    assert central.next_slot(weekly, now) == _at("2026-12-14T03:00:00")


def test_a_schedule_is_made_safe_and_described_in_words(api):
    settings = api.settings
    clean = central.clean_schedule(
        settings,
        {"enabled": True, "frequency": "weekly", "hour": 99, "weekday": 9, "keep_last": 4, "keep_days": 30},
    )
    assert clean["hour"] == 23 and clean["weekday"] == 6 and clean["keep_last"] == 4
    assert central.schedule_line(clean) == "Every Sunday at 23:00 UTC"
    with pytest.raises(central.BackupError):
        central.clean_schedule(settings, {"frequency": "yearly"})
    assert central.schedule_line({**clean, "enabled": False}) == "Off"


async def test_a_project_off_the_schedule_is_left_alone_by_the_scheduler(api, monkeypatch):
    settings = api.settings.model_copy(
        update={"backup_endpoint": "http://x", "backup_access_key": "a", "backup_secret_key": "s"}
    )
    project = await _project("paused")
    project.details = {"backup_schedule": {"enabled": False, "frequency": "daily"}}
    await project.save()

    async def never_called(*args, **kwargs):
        raise AssertionError("a project with its schedule off was backed up")

    monkeypatch.setattr(central, "take", never_called)
    await central.run_due(settings)
    assert (await central.health(settings, project))["status"] == "off"


async def test_the_log_keeps_what_happened_even_after_a_backup_is_gone(api):
    project = await _project("logged")
    await central.log(project, "backup", "Backup complete", level="ok", backup_id="b1", actor="schedule")
    await central.log(project, "restore", "Restore failed: nope", level="error", actor="ada@example.com")
    lines = await central.log_listing(project.id)
    assert [line["kind"] for line in lines] == ["restore", "backup"]  # newest first
    assert lines[0]["level"] == "error" and lines[1]["actor"] == "schedule"


# ── restoring in place, with history left alone ─────────────────────────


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
    kept, removed = central.restore_list(listing, {"akz_login_events", "idx_login_events_when"})
    live = [line for line in kept.splitlines() if not line.startswith(";")]
    assert [line.split(None, 3)[3] for line in live] == [
        "TABLE pawabase pb_things owner",
        "TABLE DATA pawabase pb_things owner",
    ]
    assert removed == 7  # the schema, the extension and the five entries of the history table
    assert "TABLE DATA pawabase akz_login_events" not in "\n".join(live)


@needs_services
async def test_a_restore_puts_the_data_back_and_leaves_the_history_alone(api, tmp_path):
    token = uuid.uuid4().hex[:8]
    database = f"pbk_rst_{token}"
    admin = await asyncpg.connect(_on(ADMIN, "postgres"))
    await admin.execute(f'CREATE DATABASE "{database}"')
    history = sorted(central.history_tables())[0]  # a real history table's name
    db = await asyncpg.connect(_on(ADMIN, database))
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
    settings = api.settings.model_copy(
        update={
            "backup_endpoint": S3["endpoint"],
            "backup_access_key": S3["access_key"],
            "backup_secret_key": S3["secret_key"],
            "backup_bucket": f"pbk-test-{token}",
        }
    )
    os.environ["PBK_RESTORE_URL"] = _on(ADMIN, database)
    project = await Project.create(id=f"pbr-{token}", name="Shop", slug=f"shop-{token}", status="ready")
    await ProjectDatabaseBinding.create(
        project=project, provider="postgres", mode="external",
        connection_ref="env:PBK_RESTORE_URL", status="ready",
    )
    store = central.driver(settings)
    try:
        backup = await central.take(settings, project, trigger="manual", manager=ProjectManager(settings))
        assert backup.status == "complete", backup.error

        # Life goes on after the backup: data changes and is lost, a table appears, and more happens (history).
        await db.execute(
            f"""
            DELETE FROM public.books;
            UPDATE pawabase.pb_things SET name = 'changed';
            INSERT INTO pawabase.pb_things VALUES ('t3', 'three');
            CREATE TABLE public.made_later (id int);
            INSERT INTO pawabase."{history}" (thing_id, line) VALUES ('t3', 'logged after the backup');
            """
        )
        plan = await central.restore(settings, backup, dry_run=True)
        assert plan["history_kept"] == [history] and plan["tables_removed"] == ["public.made_later"]
        assert await db.fetchval("SELECT count(*) FROM public.books") == 0  # a dry run changes nothing

        report = await central.restore(settings, backup, actor="tester")
        assert report["safety_backup_id"]

        assert await db.fetchval("SELECT count(*) FROM public.books") == 2
        assert await db.fetchval("SELECT name FROM pawabase.pb_things WHERE id = 't1'") == "one"
        assert await db.fetchval("SELECT count(*) FROM pawabase.pb_things WHERE id = 't3'") == 0
        assert await db.fetchval("SELECT to_regclass('public.made_later')") is None
        lines = [r["line"] for r in await db.fetch(f'SELECT line FROM pawabase."{history}" ORDER BY id')]
        assert lines == ["logged before the backup", "logged after the backup"]  # history was not rewound
        # The link from history to state is back (checked from now on), though a row now points at a thing that is gone.
        assert await db.fetchval(
            "SELECT count(*) FROM pg_constraint WHERE conname = $1", f"{history}_thing_fk"
        ) == 1

        log = await central.log_listing(project.id)
        assert any(line["kind"] == "restore" and line["level"] == "ok" for line in log)
        kinds = {row.trigger for row in await DatabaseBackup.filter(project_id=project.id)}
        assert kinds == {"manual", "before-restore"}  # the safety backup is kept, so the restore can be undone
    finally:
        for row in await DatabaseBackup.filter(project_id=project.id):
            for key in (row.storage_key, row.manifest_key):
                if key:
                    await store.delete(key)
        await store.close()
        await db.close()
        await admin.execute(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)')
        await admin.close()


# ── backups follow the plan ─────────────────────────────────────────────

PLANS = {
    "free": {"database_backup_every_hours": 0},
    "starter": {"database_backup_every_hours": 168, "database_backup_keep_days": 7},
    "pro": {"database_backup_every_hours": 24, "database_backup_keep_days": 30},
    "business": {"database_backup_every_hours": 1, "database_backup_keep_days": 30},
}


async def _planned(slug: str, plan: dict | None, saved: dict | None = None) -> Project:
    return await Project.create(
        id=f"plan-{slug}",
        name=slug,
        slug=slug,
        status="ready",
        limits=plan or {},
        details={"backup_schedule": saved} if saved else {},
    )


async def test_a_project_with_no_plan_limits_may_back_up_as_often_as_it_likes(api):
    project = await _planned("selfhosted", None)
    assert central.allowance(project) == {
        "allowed": True,
        "every_hours": 1,
        "keep_days": 0,
        "frequencies": ["hourly", "daily", "weekly"],
    }


async def test_a_project_with_limits_that_do_not_mention_backups_has_none_yet(api):
    project = await _planned("stopped", {"max_environments": 3, "rate_limit": 60})
    assert central.allowance(project)["allowed"] is False


@pytest.mark.parametrize(
    ("plan", "allowed", "frequencies"),
    [
        ("free", False, []),
        ("starter", True, ["weekly"]),
        ("pro", True, ["daily", "weekly"]),
        ("business", True, ["hourly", "daily", "weekly"]),
    ],
)
async def test_the_plan_decides_whether_and_how_often(api, plan, allowed, frequencies):
    project = await _planned(f"p-{plan}", PLANS[plan])
    got = central.allowance(project)
    assert got["allowed"] is allowed and got["frequencies"] == frequencies


async def test_a_free_project_is_refused_a_backup_and_never_scheduled(api, monkeypatch):
    settings = api.settings.model_copy(
        update={"backup_endpoint": "http://x", "backup_access_key": "a", "backup_secret_key": "s"}
    )
    project = await _planned("freebie", PLANS["free"])
    with pytest.raises(central.BackupError, match="paid plan"):
        await central.take(settings, project, trigger="manual")
    assert await DatabaseBackup.filter(project_id=project.id).count() == 0
    assert central.schedule_of(settings, project)["enabled"] is False
    assert (await central.health(settings, project))["status"] == "locked"

    async def never(*args, **kwargs):
        raise AssertionError("a free project was backed up by the schedule")

    monkeypatch.setattr(central, "take", never)
    await central.run_due(settings)


async def test_a_schedule_cannot_be_more_frequent_than_the_plan_and_follows_a_plan_change(api):
    settings = api.settings
    starter = await _planned("weekly-only", PLANS["starter"])
    with pytest.raises(central.BackupError, match="at most every 168 hours"):
        central.clean_schedule(settings, {"frequency": "daily", "hour": 3}, starter)
    with pytest.raises(central.BackupError, match="up to 7 days"):
        central.clean_schedule(settings, {"frequency": "weekly", "keep_days": 30}, starter)
    assert central.clean_schedule(settings, {"frequency": "weekly", "keep_days": 7}, starter)["keep_days"] == 7
    # A project that chose hourly while on Business is moved to what its plan now allows after a downgrade.
    downgraded = await _planned("downgraded", PLANS["pro"], {"frequency": "hourly", "enabled": True})
    assert central.schedule_of(settings, downgraded)["frequency"] == "daily"
    business = await _planned("upgraded", PLANS["business"], {"frequency": "hourly", "enabled": True})
    assert central.schedule_of(settings, business)["frequency"] == "hourly"


async def test_automatic_backups_are_off_until_the_owner_turns_them_on(api, monkeypatch):
    settings = api.settings.model_copy(
        update={"backup_endpoint": "http://x", "backup_access_key": "a", "backup_secret_key": "s"}
    )
    project = await _planned("optin", PLANS["pro"])
    assert central.schedule_of(settings, project)["enabled"] is False
    assert (await central.health(settings, project))["status"] == "off"

    async def never(*args, **kwargs):
        raise AssertionError("a project that never turned backups on was backed up")

    monkeypatch.setattr(central, "take", never)
    await central.run_due(settings)
    project.details = {"backup_schedule": {"enabled": True, "frequency": "daily"}}
    assert central.schedule_of(settings, project)["enabled"] is True
