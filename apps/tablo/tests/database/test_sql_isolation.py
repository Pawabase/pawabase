"""Developer SQL on a schema-shared Postgres reaches its own environment and nothing else."""

import uuid
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from gatekit import PawabaseError
from tablo.database.console import fetch_read_only
from tablo.database.internal import _documents
from tablo.engine import isolation
from tablo.engine.isolation import developer_source, role_name, role_url
from tablo.engine.source import DataSourcePool
from tortoise.context import TortoiseContext

from tests.conftest import ADMIN_URL, postgres_only

pytestmark = [pytest.mark.skipif(not ADMIN_URL, reason="no Postgres for tablo's tests"), postgres_only]


def schema_url(url, schema):
    return url + ("&" if "?" in url else "?") + f"schema={schema}"


@pytest.fixture
async def world(database_url):
    # Transactions run inside a Tortoise context, as they do in the server.
    async with TortoiseContext():
        async for value in _world(database_url):
            yield value


async def _world(url):
    pool = DataSourcePool()
    tag = uuid.uuid4().hex[:8]
    mine, theirs = f"pbt_{tag}_a", f"pbt_{tag}_b"
    admin = await pool.get(url, alias="admin")
    own = await pool.get(schema_url(url, mine), alias="a")
    other = await pool.get(schema_url(url, theirs), alias="b")
    await own.client.execute_script(
        "CREATE TABLE orders (id int primary key, total int); INSERT INTO orders VALUES (1, 10)"
    )
    await other.client.execute_script(
        "CREATE TABLE orders (id int primary key, total int); INSERT INTO orders VALUES (2, 99)"
    )
    await admin.client.execute_script(
        f"CREATE TABLE public.pbt_{tag}_platform (secret text); INSERT INTO public.pbt_{tag}_platform VALUES ('x')"
    )
    platform = SimpleNamespace(
        settings=SimpleNamespace(sql_isolation="role", secret="test-master-key", listen_url="", data_url=""), sources=pool
    )
    state = SimpleNamespace(source=lambda: pool.get(schema_url(url, mine), alias="a"))
    yield SimpleNamespace(
        platform=platform, state=state, own=own, admin=admin, mine=mine, theirs=theirs, tag=tag
    )
    await pool.close()
    cleanup = DataSourcePool()
    admin = await cleanup.get(url, alias="cleanup")
    await admin.client.execute_script(
        f'DROP SCHEMA IF EXISTS "{mine}" CASCADE; DROP SCHEMA IF EXISTS "{theirs}" CASCADE'
    )
    role = role_name(mine)
    if await admin.fetch("SELECT 1 FROM pg_roles WHERE rolname = $1", [role]):
        await admin.client.execute_script(f'DROP OWNED BY "{role}"; DROP ROLE "{role}"')
    await admin.client.execute_script(f"DROP TABLE IF EXISTS public.pbt_{tag}_platform")
    await cleanup.close()
    isolation._ready.clear()


async def test_own_schema_is_open_and_everything_else_is_not(world):
    sql = await developer_source(world.platform, world.state)
    assert sql is not world.own
    assert await sql.fetch("SELECT total FROM orders") == [{"total": 10}]
    with pytest.raises(Exception, match="permission denied"):
        await sql.fetch(f'SELECT * FROM "{world.theirs}".orders')
    with pytest.raises(Exception, match="permission denied"):
        await sql.fetch(f"SELECT * FROM public.pbt_{world.tag}_platform")


async def test_sql_cannot_switch_back_to_the_platform_user(world):
    sql = await developer_source(world.platform, world.state)
    with pytest.raises(Exception, match="permission denied"):
        await sql.fetch("SELECT set_config('role', 'postgres', false)")
    with pytest.raises(Exception, match="permission denied"):
        await sql.execute("SET ROLE postgres")
    assert (await sql.fetch("SELECT current_user AS who, session_user AS s"))[0] == {
        "who": role_name(world.mine),
        "s": role_name(world.mine),
    }


async def test_console_ddl_works_and_the_platform_keeps_access(world):
    sql = await developer_source(world.platform, world.state)
    await sql.execute("ALTER TABLE orders ADD COLUMN note text")  # a table the platform made
    await sql.execute("CREATE TABLE notes (id int)")
    await sql.execute("INSERT INTO notes VALUES (5)")
    assert await world.own.fetch("SELECT id FROM notes") == [{"id": 5}]
    await world.own.execute(
        "ALTER TABLE notes ADD COLUMN body text"
    )  # the platform still owns what it needs


async def test_reads_are_read_only_in_the_database(world):
    sql = await developer_source(world.platform, world.state)
    assert await fetch_read_only(sql, "SELECT id FROM orders") == [{"id": 1}]
    with pytest.raises(PawabaseError):
        await fetch_read_only(
            sql, "WITH gone AS (DELETE FROM orders RETURNING id) SELECT * FROM gone"
        )
    # A function that writes, called from a SELECT: the parser cannot see it; the read-only transaction stops it.
    await sql.execute(
        "CREATE FUNCTION wipe() RETURNS int LANGUAGE sql AS $$ DELETE FROM orders RETURNING 1 $$"
    )
    with pytest.raises(Exception, match="read-only"):
        await fetch_read_only(sql, "SELECT wipe()")
    assert await sql.fetch("SELECT count(*) AS n FROM orders") == [{"n": 1}]
    # Describing statements read; EXPLAIN ANALYZE would execute its statement, and the transaction refuses that.
    assert await fetch_read_only(sql, "EXPLAIN SELECT * FROM orders")
    assert (await fetch_read_only(sql, "SHOW search_path"))[0]["search_path"].startswith(world.mine)
    with pytest.raises(Exception, match="read-only"):
        await fetch_read_only(sql, "EXPLAIN ANALYZE DELETE FROM orders")
    assert await sql.fetch("SELECT count(*) AS n FROM orders") == [{"n": 1}]


async def test_isolation_off_uses_the_platform_connection(world):
    world.platform.settings.sql_isolation = "off"
    assert await developer_source(world.platform, world.state) is world.own


async def test_a_role_that_cannot_be_made_refuses_sql(world, monkeypatch):
    async def denied(*args):
        raise RuntimeError("permission denied to create role")

    monkeypatch.setattr(isolation, "ensure_role", denied)
    with pytest.raises(PawabaseError) as info:
        await developer_source(world.platform, world.state)
    assert info.value.status == 503


def test_role_url_replaces_only_the_credentials():
    url = role_url("postgres://u:p@db:5432/x?schema=s&minsize=1", "r", "pw")
    assert url == "postgres://r:pw@db:5432/x?schema=s&minsize=1"


def test_the_role_logs_in_past_a_pooler():
    url = "postgres://tablo:x@pgbouncer:6432/pawabase?schema=public"
    settings = SimpleNamespace(listen_url="postgres://tablo:x@db:24583/pawabase", data_url="")
    assert role_url(isolation.direct_url(settings, url), "r", "p") == "postgres://r:p@db:24583/pawabase?schema=public"
    settings.data_url = url  # resource data somewhere else: that address is the one to use
    assert isolation.direct_url(settings, url) == url


async def test_a_user_with_createrole_is_enough(world, database_url):
    """What docker/db/roles.sql gives tablo, which is not a superuser."""
    name = f"pbt_{world.tag}_tablo"
    db = urlsplit(database_url).path.strip("/")
    await world.admin.client.execute_script(
        f'CREATE ROLE {name} LOGIN CREATEROLE PASSWORD \'x\'; GRANT CONNECT ON DATABASE "{db}" TO {name} WITH GRANT OPTION; '
        f'ALTER SCHEMA "{world.mine}" OWNER TO {name}; ALTER TABLE "{world.mine}".orders OWNER TO {name}'
    )
    try:
        url = role_url(schema_url(database_url, world.mine), name, "x")
        state = SimpleNamespace(source=lambda: world.platform.sources.get(url, alias="tablo"))
        sql = await developer_source(world.platform, state)
        await sql.execute("CREATE TABLE made_here (id int)")
        assert await sql.fetch("SELECT total FROM orders") == [{"total": 10}]
        assert await (await state.source()).fetch("SELECT id FROM made_here") == []
    finally:
        await world.admin.client.execute_script(
            f'DROP OWNED BY {name} CASCADE; DROP OWNED BY "{role_name(world.mine)}" CASCADE; DROP ROLE "{role_name(world.mine)}"; DROP ROLE {name}'
        )


async def test_json_columns_are_found_by_their_type(world):
    """Text that only looks like JSON stays text."""
    sql = await developer_source(world.platform, world.state)
    query = """SELECT '["a"]'::jsonb AS list, '{"b": 1}'::json AS thing, '[not json' AS words, 1 AS n"""
    assert await _documents(sql, query, await sql.fetch(query)) == {"list": {"type": "json"}, "thing": {"type": "json"}}
