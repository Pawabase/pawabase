"""The project's tables, and what a gate reads, from the files a service writes."""

import json
import sqlite3
from datetime import UTC, datetime

import pytest
from gatekit.data import DataUnavailable, NeedsPostgres, SqliteData, data_for
from gatekit.direct import directory_for

FIELDS = [
    {"name": "title", "type": "string"},
    {"name": "done", "type": "boolean"},
    {"name": "extra", "type": "json"},
    {"name": "stock", "type": "integer"},
]


@pytest.fixture
async def data(tmp_path):
    meta = sqlite3.connect(tmp_path / "meta.db")
    meta.execute("CREATE TABLE pb_resources (name TEXT, 'table' TEXT, primary_key TEXT, id_type TEXT, fields TEXT, timestamps INT, realtime INT)")
    meta.execute("INSERT INTO pb_resources VALUES ('tasks', 'tasks', 'id', 'ulid', ?, 1, 0)", [json.dumps(FIELDS)])
    meta.execute("CREATE TABLE pb_schemas (name TEXT, fields TEXT)")
    meta.execute("CREATE TABLE pb_policies (name TEXT, description TEXT, condition TEXT)")
    meta.execute("INSERT INTO pb_policies VALUES ('staff', '', '{\"all\": []}')")
    meta.commit()
    public = sqlite3.connect(tmp_path / "public.db")
    public.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, done INT, extra TEXT, stock INT, created_at TEXT, updated_at TEXT)")
    public.commit()
    store = data_for(f"sqlite://{tmp_path}")
    assert isinstance(store, SqliteData)
    yield store
    await store.close()


async def test_rows_come_back_as_they_went_in(data):
    made = await data.create("tasks", {"title": "Ship", "done": True, "extra": {"a": [1]}, "stock": 2})
    assert made["done"] is True and made["extra"] == {"a": [1]} and len(made["id"]) == 26
    assert (await data.update("tasks", made["id"], {"done": False}))["done"] is False
    page = await data.list("tasks", filters={"done": False}, sort="-title", limit=5)
    assert page["total"] == 1 and page["data"][0]["title"] == "Ship"
    assert (await data.delete("tasks", made["id"]))["id"] == made["id"]
    assert await data.get("tasks", made["id"]) is None


async def test_a_transaction_is_all_or_nothing(data):
    row = await data.create("tasks", {"title": "a", "stock": 1})
    results = await data.transaction([{"op": "increment", "resource": "tasks", "id": row["id"], "data": {"stock": 4}}])
    assert results[0]["stock"] == 5
    with pytest.raises(DataUnavailable):
        await data.transaction([{"op": "delete", "resource": "tasks", "id": row["id"]}, {"op": "create", "resource": "tasks", "data": {"nope": 1}}])
    assert (await data.get("tasks", row["id"]))["stock"] == 5


async def test_sql_reads_read_only_and_never_leaves_the_file(data, tmp_path):
    await data.create("tasks", {"title": "a", "done": True})
    found = await data.sql("SELECT title, done FROM public.tasks WHERE title = $1", ["a"])
    assert found == {"columns": ["title", "done"], "rows": [{"title": "a", "done": True}], "row_count": 1}
    assert (await data.sql("UPDATE tasks SET stock = 3", write=True))["row_count"] == 1
    for sql, write in (("DELETE FROM tasks", False), (f"ATTACH '{tmp_path}/meta.db' AS m", True)):
        with pytest.raises(DataUnavailable):
            await data.sql(sql, write=write)


async def test_search_by_meaning_says_what_it_needs(data):
    with pytest.raises(NeedsPostgres) as refused:
        await data.search("tasks", vector=[0.1])
    assert refused.value.code == "needs_postgres"


async def test_a_gate_reads_keys_and_policies_from_the_files(data, tmp_path):
    directory = directory_for(f"sqlite://{tmp_path}")
    assert await directory.policies() == [{"name": "staff", "description": "", "condition": {"all": []}}]
    with pytest.raises(Exception, match="unable to open"):  # idhub has not made its file yet: the kit asks idhub instead
        await directory.api_key("h")
    idhub = sqlite3.connect(tmp_path / "idhub.db")
    idhub.execute("CREATE TABLE api_keys (id, key_hash, role, scopes, allowed_ips, allowed_routes, expires_at, revoked_at)")
    ends = datetime(2030, 1, 1, tzinfo=UTC)
    idhub.execute("INSERT INTO api_keys VALUES ('k', 'h', 'secret', '[\"a\"]', '[]', '[]', ?, NULL)", [ends.isoformat()])
    idhub.execute("CREATE TABLE settings (id, settings)")
    idhub.execute("INSERT INTO settings VALUES (1, '{\"cors_origins\": [\"https://a.test\"], \"maintenance\": {\"on\": true}}')")
    idhub.commit()
    found = await directory.api_key("h")
    assert found["key"]["expires_at"] == ends and found["key"]["revoked_at"] is None
    assert found["rules"] == {"cors_origins": ["https://a.test"], "ip_allowlist": None, "maintenance": {"on": True}}
    assert await directory.api_key("other") is None
    await directory.close()
