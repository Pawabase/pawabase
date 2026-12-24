"""The Tortoise client: transactions, attached schemas, and what a confined connection may not do."""

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta, timezone

import pytest
import sqlite_models
from gatekit.database import database
from gatekit.sqlite.address import Address
from gatekit.sqlite.client import Client
from tortoise.context import TortoiseContext
from tortoise.exceptions import OperationalError, TransactionManagementError


@pytest.fixture
async def make(tmp_path):
    made = []

    async def build(schema="public", **options):
        client = Client(str(tmp_path), schema=schema, connection_name=f"c{len(made)}", **options)
        await client.create_connection(with_db=True)
        made.append(client)
        return client

    async with TortoiseContext() as context:
        await context.init(db_url=f"sqlite://{tmp_path / 'context'}", modules={"models": ["sqlite_models"]})
        yield build
    for client in made:
        await client.close()


async def test_a_statement_reports_the_rows_it_changed_not_its_triggers(make):
    db = await make()
    await db.execute_script(
        "CREATE TABLE t (id INTEGER PRIMARY KEY, n INT); CREATE TABLE log (id INTEGER);"
        "CREATE TRIGGER tr AFTER UPDATE ON t BEGIN INSERT INTO log VALUES (NEW.id); INSERT INTO log VALUES (NEW.id); END;"
        "INSERT INTO t (n) VALUES (1), (2)"
    )
    count, _ = await db.execute_query("UPDATE t SET n = n + $1", [5])
    assert count == 2
    count, rows = await db.execute_query("UPDATE t SET n = 0 WHERE id = $1 RETURNING id, n", [1])
    assert count == 1 and dict(rows[0]) == {"id": 1, "n": 0}
    assert (await db.execute_query("UPDATE t SET n = 0 WHERE id = 99"))[0] == 0
    assert await db.execute_insert("INSERT INTO t (n) VALUES (?)", [9]) == 3


async def test_moments_sort_by_time_whatever_zone_they_came_in(make):
    db = await make()
    await db.execute_script("CREATE TABLE t (at TEXT)")
    noon = datetime(2026, 1, 1, 12, tzinfo=UTC)
    for value in (noon, (noon + timedelta(minutes=30)).astimezone(timezone(timedelta(hours=-5))), noon - timedelta(microseconds=1)):
        await db.execute_query("INSERT INTO t VALUES ($1)", [value])
    rows = await db.execute_query_dict("SELECT at FROM t WHERE at >= $1 ORDER BY at", [noon])
    assert [datetime.fromisoformat(r["at"]) for r in rows] == [noon, noon + timedelta(minutes=30)]


async def test_a_transaction_rolls_back_and_nests(make):
    db = await make()
    await db.execute_script("CREATE TABLE t (n INT)")
    with pytest.raises(RuntimeError):
        async with db._in_transaction() as tx:
            await tx.execute_query("INSERT INTO t VALUES (1)")
            raise RuntimeError
    async with db._in_transaction() as tx:
        await tx.execute_query("INSERT INTO t VALUES (2)")
        with pytest.raises(RuntimeError):
            async with tx._in_transaction() as inner:
                await inner.execute_query("INSERT INTO t VALUES (3)")
                raise RuntimeError
    assert [r["n"] for r in await db.execute_query_dict("SELECT n FROM t")] == [2]


async def test_two_writers_that_read_first_both_count(make):
    """The case a deferred transaction gets wrong: read, then write, in two connections at once."""
    one, two = await make(), await make()
    await one.execute_script("CREATE TABLE t (n INT); INSERT INTO t VALUES (0)")

    async def add(db):
        for _ in range(25):
            async with db._in_transaction() as tx:
                n = (await tx.execute_query_dict("SELECT n FROM t"))[0]["n"]
                await tx.execute_query("UPDATE t SET n = $1", [n + 1])

    await asyncio.gather(add(one), add(two))
    assert (await one.execute_query_dict("SELECT n FROM t"))[0]["n"] == 50


async def test_a_transaction_that_cannot_begin_gives_its_lock_back(make, tmp_path):
    db = await make()
    await db.execute_script("CREATE TABLE t (n INT); PRAGMA busy_timeout=50")
    other = sqlite3.connect(Address(tmp_path).file, isolation_level=None)
    other.execute("BEGIN IMMEDIATE")
    with pytest.raises(TransactionManagementError):
        async with db._in_transaction():
            pass
    other.execute("ROLLBACK")
    other.close()
    async with asyncio.timeout(2), db._in_transaction() as tx:
        await tx.execute_query("INSERT INTO t VALUES (1)")


async def test_an_attached_schema_is_the_same_name_in_both(make):
    idhub, tablo = await make("idhub", attach="meta"), await make("meta")
    await idhub.execute_script('CREATE TABLE "meta"."pb_policies" (name TEXT); INSERT INTO meta.pb_policies VALUES (\'staff\')')
    assert await tablo.execute_query_dict("SELECT name FROM meta.pb_policies") == [{"name": "staff"}]


@pytest.mark.parametrize(
    "sql",
    [
        "ATTACH DATABASE '{folder}/idhub.db' AS other",
        "VACUUM INTO '{folder}/copy.db'",
        "PRAGMA writable_schema=ON",
        "PRAGMA journal_mode=DELETE",
        "PRAGMA user_version=9",
        "PRAGMA query_only=OFF",
        "SELECT load_extension('x')",
    ],
)
async def test_a_confined_connection_stays_in_its_file(make, tmp_path, sql):
    await make("idhub")
    db = await make(confined="1")
    with pytest.raises((OperationalError, sqlite3.DatabaseError)):
        await db.execute_query(sql.format(folder=tmp_path))
    assert not (tmp_path / "copy.db").exists()


async def test_a_confined_connection_still_does_ordinary_work(make):
    db = await make(confined="1")
    await db.execute_script("CREATE TABLE t (id INTEGER PRIMARY KEY, n INT); CREATE INDEX i ON t (n); ALTER TABLE t ADD COLUMN m INT")
    assert [r["name"] for r in await db.execute_query_dict('PRAGMA table_info("t")')] == ["id", "n", "m"]
    async with db._in_transaction() as tx:
        await tx.execute_query("INSERT INTO t (n) VALUES (1)")


async def test_a_read_only_connection_cannot_write(make):
    db = await make()
    await db.execute_script("CREATE TABLE t (n INT)")
    reader = await make(read_only="1", confined="1")
    for sql in ("INSERT INTO t VALUES (1)", "WITH x AS (SELECT 1) DELETE FROM t", "DROP TABLE t"):
        with pytest.raises(OperationalError):
            await reader.execute_query(sql)


async def test_a_running_statement_can_be_stopped(make):
    db = await make(confined="1")
    endless = "WITH RECURSIVE c(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM c) SELECT count(*) FROM c"
    running = asyncio.create_task(db.execute_query(endless))
    await asyncio.sleep(0.2)
    db.interrupt()
    async with asyncio.timeout(2):
        with pytest.raises(OperationalError, match="interrupted"):
            await running
    assert await db.execute_query_dict("SELECT 1 AS n") == [{"n": 1}]


async def test_models_of_a_shared_schema_are_made_in_its_file(tmp_path):
    config = database(f"sqlite://{tmp_path}", generate_schemas=True, schema="idhub", shares=("meta",))
    async with TortoiseContext() as context:
        await context.init(db_url=config.url, modules={"models": ["sqlite_models"]})
        await context.generate_schemas()
        await sqlite_models.Note.create(owner="ada", slug="x")
        assert await sqlite_models.Note.filter(owner="ada").count() == 1
    raw = sqlite3.connect(tmp_path / "meta.db")
    assert {r[0] for r in raw.execute("SELECT type FROM sqlite_master WHERE tbl_name = 'pb_notes'")} == {"table", "index"}
    assert raw.execute("SELECT owner FROM pb_notes").fetchall() == [("ada",)]
