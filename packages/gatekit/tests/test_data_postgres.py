"""Writes from flows on a real Postgres (``GATEKIT_TEST_POSTGRES``): many at the same moment."""

from __future__ import annotations

import asyncio
import os
import uuid

import asyncpg
import pytest

from gatekit.data.pg import DataUnavailable, PostgresData

URL = os.environ.get("GATEKIT_TEST_POSTGRES")
pytestmark = pytest.mark.skipif(not URL, reason="no Postgres to write to")


@pytest.fixture
async def data():
    name = f"gatekit_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(URL)
    await admin.execute(f"CREATE DATABASE {name}")
    url = URL.rsplit("/", 1)[0] + f"/{name}"
    conn = await asyncpg.connect(url)
    await conn.execute(
        "CREATE SCHEMA meta; CREATE TABLE meta.pb_resources (name text, \"table\" text, primary_key text, id_type text, fields jsonb, timestamps bool);"
        "INSERT INTO meta.pb_resources VALUES ('products', 'products', 'id', 'ulid', '[]', true);"
        "CREATE TABLE products (id text PRIMARY KEY, stock bigint, price double precision, created_at timestamptz, updated_at timestamptz);"
        "INSERT INTO products VALUES ('p', 1000, NULL, now(), now())"
    )
    await conn.close()
    data = PostgresData(url)
    yield data
    await data.close()
    await admin.execute(f"DROP DATABASE {name} WITH (FORCE)")
    await admin.close()


def add(**amounts):
    return [{"op": "increment", "resource": "products", "id": "p", "data": amounts}]


async def test_a_hundred_at_once_all_count_and_none_waits_forever(data):
    found = await asyncio.wait_for(asyncio.gather(*(data.transaction(add(stock=-1)) for _ in range(100))), 20)
    assert sorted(row[0]["stock"] for row in found) == list(range(900, 1000))  # each saw a number of its own


async def test_numbers_of_either_kind_and_a_missing_record(data):
    [row] = await data.transaction(add(stock=-2.0, price=1.5))
    assert (row["stock"], row["price"]) == (998, 1.5)
    assert await data.transaction([{"op": "increment", "resource": "products", "id": "nope", "data": {"stock": 1}}]) == [None]


async def test_definitions_are_read_once_for_many_steps_and_a_new_table_is_found_at_once(data, monkeypatch):
    reads = []
    resources = data.resources

    async def counting():
        reads.append(1)
        return await resources()

    monkeypatch.setattr(data, "resources", counting)
    await asyncio.gather(*(data.get("products", "p") for _ in range(30)))
    assert len(reads) == 1
    await data.sql("CREATE TABLE notes (id text PRIMARY KEY, body text, created_at timestamptz, updated_at timestamptz)", write=True)
    await data.sql("INSERT INTO meta.pb_resources VALUES ('notes', 'notes', 'id', 'ulid', '[]', true)", write=True)
    assert (await data.create("notes", {"body": "hello"}))["body"] == "hello"
    assert len(reads) == 2


async def test_what_a_flows_own_sql_sets_does_not_stay_on_the_connection(data):
    await asyncio.gather(*(data.sql("SELECT set_config('search_path', 'meta', false), set_config('statement_timeout', '5', false)") for _ in range(10)))
    for _ in range(6):
        [row] = (await data.sql("SELECT current_setting('search_path') AS path, current_setting('statement_timeout') AS timeout"))["rows"]
        assert row == {"path": "public", "timeout": "0"}
    assert (await data.get("products", "p"))["id"] == "p"


async def test_several_writes_happen_together_or_not_at_all(data):
    with pytest.raises(DataUnavailable):
        await data.transaction([*add(stock=-1), {"op": "create", "resource": "products", "data": {"id": "p", "stock": 1}}])
    assert (await data.get("products", "p"))["stock"] == 1000
