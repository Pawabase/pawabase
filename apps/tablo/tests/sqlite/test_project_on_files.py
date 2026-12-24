"""What a project on SQLite does differently: its schemas are files, SQL a person wrote stays inside one of them, and what only Postgres has is
refused in words Studio can show. Always on SQLite, whichever engine the other tests run on."""

import asyncio
import time

import pytest
from gatekit.sqlite import Address
from gatekit.sqlite.connection import connect, on
from tablo.database.console import run_within
from tablo.database.copy import copy_resource
from tablo.engine.source import DataSource
from tablo.structure import drift
from tablo.structure.watch import FileWatch
from tortoise.backends.base.executor import EXECUTOR_CACHE

from tests.conftest import ServiceError

ENV = "/rest/v1/manage"
FOREVER = "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM n) SELECT count(*) AS n FROM n"


@pytest.fixture
def database_url(tmp_path):
    # Tortoise keeps statements by connection name, for a process that has one engine. Here the tests around these may be on Postgres.
    EXECUTOR_CACHE.clear()
    yield f"sqlite://{tmp_path / 'sqlite'}"
    EXECUTOR_CACHE.clear()


@pytest.fixture
async def notes(api):
    await api.studio.post(f"{ENV}/resources", json={"name": "notes", "fields": [{"name": "title", "type": "string", "indexed": True}]})
    await api.studio.post(f"{ENV}/resources/notes/schema/apply", json={})
    await api.studio.post(f"{ENV}/resources/notes/records", json={"title": "first"})
    return api


async def query(api, sql, allow_write=False):
    return await api.studio.post(f"{ENV}/database/query", json={"sql": sql, "allow_write": allow_write})


async def test_studio_is_told_what_needs_postgres(api):
    api.settings.off = "logs, flowrun"
    told = await api.studio.get(f"{ENV}/database/engine")
    assert told["engine"] == "sqlite"
    assert {"vector", "capture", "connect", "engine_metrics"} <= set(told["needs_postgres"]) and "logs" not in told["needs_postgres"]
    assert told["off"] == ["flowrun", "logs"]


async def test_definitions_and_rows_are_in_different_files(notes, database_url):
    folder = Address.parse(database_url).folder
    assert {"meta.db", "public.db"} <= {file.name for file in folder.iterdir()}
    overview = await notes.studio.get(f"{ENV}/database")
    assert [(t["schema"], t["name"], t["locked"]) for t in overview["tables"] if t["name"] == "notes"] == [("public", "notes", False)]


async def test_another_services_file_is_listed_locked_and_readable(notes, database_url):
    other = await connect(Address.parse(database_url).of("idhub"))
    await on(other, lambda db: (db.execute("CREATE TABLE users (id INTEGER, email TEXT, password_hash TEXT)"), db.commit()))
    await on(other, lambda db: (db.execute("INSERT INTO users VALUES (1, 'a@b.c', 'secret-hash')"), db.commit()))
    await other.close()
    notes.settings.studio_database_url = database_url
    overview = await notes.studio.get(f"{ENV}/database")
    assert {s["name"]: s["locked"] for s in overview["schemas"]}["idhub"] is True
    row = (await notes.studio.get(f"{ENV}/database/tables/users/rows", params={"schema": "idhub"}))["data"][0]
    assert row["email"] == "a@b.c" and row["password_hash"] != "secret-hash"
    with pytest.raises(ServiceError) as refused:
        await notes.studio.delete(f"{ENV}/database/tables/users", params={"schema": "idhub"})
    assert refused.value.status == 403


async def test_a_vector_field_is_refused_when_it_is_made(api):
    field = {"name": "meaning", "type": "vector", "dimensions": 3}
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{ENV}/resources", json={"name": "articles", "fields": [field]})
    assert refused.value.status == 501
    assert "Postgres" in str(refused.value.body) and "needs_postgres" in str(refused.value.body)


async def test_the_sql_editor_reads_writes_and_explains(notes):
    assert (await query(notes, "SELECT title FROM notes"))["rows"] == [{"title": "first"}]
    assert (await query(notes, "EXPLAIN QUERY PLAN SELECT * FROM notes WHERE title = 'first'"))["rows"]
    await query(notes, "UPDATE notes SET title = 'second'", allow_write=True)
    assert (await query(notes, "SELECT title FROM notes"))["rows"] == [{"title": "second"}]


@pytest.mark.parametrize(
    "sql",
    [
        "ATTACH DATABASE 'idhub.db' AS other",
        "VACUUM INTO '/tmp/copy.db'",
        "PRAGMA journal_mode = DELETE",
        "PRAGMA writable_schema = ON",
        "SELECT load_extension('x')",
        "CREATE TABLE mine (id INTEGER)",
        "SELECT * FROM meta.pb_policies",
    ],
)
async def test_the_sql_editor_cannot_leave_the_file(notes, sql):
    with pytest.raises(ServiceError):
        await query(notes, sql, allow_write=True)
    assert (await query(notes, "SELECT title FROM notes"))["rows"] == [{"title": "first"}]


async def test_a_statement_that_takes_too_long_is_stopped_and_the_next_one_runs(notes, database_url):
    source = await DataSource(f"{database_url}?schema=public", "slow").connect()
    try:
        began = time.monotonic()
        with pytest.raises(TimeoutError):
            await run_within(source, source.fetch(FOREVER), 0.3)
        assert (await asyncio.wait_for(source.fetch("SELECT 1 AS one"), 5))[0]["one"] == 1
        assert time.monotonic() - began < 5
    finally:
        await source.close()


async def test_a_restored_table_has_its_rows_and_indexes(notes):
    await notes.studio.post(f"{ENV}/resources/notes/delete", json={"confirm": "notes"})
    deleted = (await notes.studio.get(f"{ENV}/schema/deleted"))["data"][0]
    await notes.studio.post(f"{ENV}/schema/deleted/{deleted['id']}/restore")
    source = await (await notes.platform.state()).source()
    assert (await source.fetch("SELECT title FROM notes")) == [{"title": "first"}]
    indexes = await source.fetch("SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'notes'")
    assert any("title" in index["name"] for index in indexes)


async def test_a_change_made_by_another_process_is_noticed(notes, database_url, monkeypatch):
    noticed = asyncio.Event()
    monkeypatch.setattr(drift, "forget", noticed.set)
    monkeypatch.setattr(FileWatch, "EVERY", 0.05)
    watch = FileWatch(f"{database_url}?schema=public")
    watch.start()
    try:
        await asyncio.wait_for(noticed.wait(), 5)
        noticed.clear()
        await asyncio.sleep(0.2)
        assert not noticed.is_set()  # rows and time change nothing
        other = await connect(Address.parse(database_url).of("public"))
        await on(other, lambda db: (db.execute("ALTER TABLE notes ADD COLUMN extra TEXT"), db.commit()))
        await other.close()
        await asyncio.wait_for(noticed.wait(), 5)
    finally:
        await watch.stop()


async def test_rows_can_be_copied_out(notes, tmp_path):
    state = await notes.platform.state()
    target = await DataSource(f"sqlite://{tmp_path}/other?schema=public", "copy-to").connect()
    try:
        report = await copy_resource(await state.source(), target, state.specs["notes"])
        assert report["status"] == "copied" and report["copied"] == 1
    finally:
        await target.close()
