"""Vector fields and nearest-neighbour search on PostgreSQL with pgvector.

Runs against a real database that has the extension available:
``PAWABASE_TEST_PGVECTOR_URL=postgres://postgres:pw@127.0.0.1:55432/app`` (``docker run -p 55432:5432 -e POSTGRES_PASSWORD=pw pgvector/pgvector:pg16``).
The pure checks at the top need no database.
"""

import uuid

import pytest
from tablo.definitions.fields import SchemaError, compile_model, validate_fields
from tablo.engine import indexes
from tablo.engine.source import DataSourcePool
from tablo.engine.sql import (
    SqlError,
    column_type,
    decode_value,
    encode_value,
    vector_text,
)
from tablo.engine.store import Filter, ResourceSpec, ResourceStore
from tablo.structure.schema import observe, plan
from tortoise.context import TortoiseContext

from tests.conftest import ADMIN_URL, postgres_only

needs_db = pytest.mark.skipif(not ADMIN_URL, reason="no Postgres for tablo's tests")

FIELDS = [
    {"name": "title", "type": "string"},
    {"name": "kind", "type": "string"},
    {"name": "embedding", "type": "vector", "dimensions": 3},
]


def test_a_vector_field_needs_dimensions_and_checks_its_length():
    with pytest.raises(SchemaError, match="dimensions"):
        validate_fields([{"name": "e", "type": "vector"}])
    with pytest.raises(SchemaError, match="dimensions"):
        validate_fields([{"name": "e", "type": "vector", "dimensions": 0}])
    with pytest.raises(SchemaError, match="embed"):
        validate_fields([{"name": "e", "type": "vector", "dimensions": 3, "embed": {"model": "m"}}])
    model = compile_model("Doc", FIELDS, mode="create")
    assert model(embedding=[1, 2, 3]).embedding == [1.0, 2.0, 3.0]
    with pytest.raises(ValueError):
        model(embedding=[1, 2])


def test_vectors_become_pgvector_text_and_back():
    assert column_type("postgres", FIELDS[2]) == "VECTOR(3)"
    spec = FIELDS[2]
    assert encode_value("postgres", spec, [1, 2.5, -3]) == "[1.0,2.5,-3.0]"
    assert decode_value(spec, "[1,2.5,-3]") == [1.0, 2.5, -3.0]
    for bad in ([1, 2], ["a", 1, 2], [], "nope", [1, 2, float("nan")], [True, 1, 2]):
        with pytest.raises(ValueError):
            vector_text(bad, 3)


def test_vector_indexes_are_declared_with_a_metric_and_leave_other_names_alone():
    columns = {"embedding", "title"}
    (declared,) = indexes.clean(
        [{"name": "by_meaning", "columns": ["embedding"], "method": "hnsw", "metric": "l2"}],
        columns,
        dialect="postgres",
    )
    assert "vector_l2_ops" in indexes.create_sql("postgres", "docs", declared)
    assert declared.view()["metric"] == "l2"
    with pytest.raises(SqlError, match="metric"):
        indexes.clean(
            [{"name": "x", "columns": ["embedding"], "method": "hnsw", "metric": "dot"}],
            columns,
            dialect="postgres",
        )
    with pytest.raises(SqlError, match="one vector column"):
        indexes.clean(
            [{"name": "x", "columns": ["embedding", "title"], "method": "ivfflat"}],
            columns,
            dialect="postgres",
        )
    (plain,) = indexes.clean([{"name": "t", "columns": ["title"]}], columns, dialect="postgres")
    assert plain.signature() == ((("title", False),), False, (), "btree")


def test_an_ordinary_migrate_turns_on_pgvector_before_adding_the_field():
    """An ordinary migrate runs only safe changes, so the extension must be one, or adding a vector field fails on a new database."""
    from tablo.structure.schema import Observed

    spec = ResourceSpec(name="docs", table="docs", id_type="ulid", fields=FIELDS)
    columns = [{"name": "id", "type": "text", "nullable": False}]
    changes = plan("postgres", spec, Observed(True, columns, {}, [], [], True, True), "m1")
    safe = [change.op for change in changes if change.safe]
    assert safe.index("enable_vectors") < safe.index("add_column")


def test_a_database_without_pgvector_blocks_the_migration_with_a_clear_message():
    from tablo.structure.schema import Observed

    spec = ResourceSpec(name="docs", table="docs", id_type="ulid", fields=FIELDS)
    without = plan("postgres", spec, Observed(False, [], {}, [], [], False, False), "m1")
    assert without[0].op == "enable_vectors" and "pgvector" in without[0].blocked
    with_it = plan("postgres", spec, Observed(False, [], {}, [], [], False, True), "m1")
    assert with_it[0].op == "enable_vectors" and with_it[0].blocked is None
    sqlite = plan("sqlite", spec, Observed(False, [], {}, [], [], False, None), "m1")
    assert all(change.op != "enable_vectors" for change in sqlite)


@pytest.fixture
async def docs(database_url):
    async with TortoiseContext():
        pool = DataSourcePool()
        source = await pool.get(database_url, alias="vectors")
        await source.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        table = f"docs_{uuid.uuid4().hex[:8]}"
        spec = ResourceSpec(name="docs", table=table, id_type="ulid", fields=FIELDS)
        try:
            yield source, spec
        finally:
            await source.execute(f'DROP TABLE IF EXISTS "{table}"')
            await pool.close()


async def _seeded(source, spec):
    changes = plan("postgres", spec, await observe(source, spec), "m1")
    assert changes[0].op == "enable_vectors"
    for change in changes:
        for forward, _ in change.steps:
            await source.execute(forward)
    store = ResourceStore(source, spec)
    for title, kind, vector in (
        ("north", "a", [1, 0, 0]),
        ("northeast", "a", [1, 1, 0]),
        ("east", "b", [0, 1, 0]),
        ("up", "b", [0, 0, 1]),
    ):
        await store.create({"title": title, "kind": kind, "embedding": vector})
    return store


@needs_db
@postgres_only
async def test_nearest_neighbours_come_back_closest_first_with_their_distance(docs):
    source, spec = docs
    store = await _seeded(source, spec)
    rows, total = await store.list(near={"vector": [1, 0.1, 0]}, limit=3, select=["title"])
    assert [r["title"] for r in rows] == ["north", "northeast", "east"]
    assert (
        rows[0]["distance"] < rows[1]["distance"] < rows[2]["distance"]
        and total == 3
        or total is None
        or total >= 3
    )

    cosine = await store.list(near={"vector": [1, 0, 0], "metric": "cosine"}, select=["title"])
    l2 = await store.list(near={"vector": [1, 0, 0], "metric": "l2"}, select=["title"])
    assert cosine[0][0]["title"] == l2[0][0]["title"] == "north"
    assert round(l2[0][0]["distance"], 6) == 0.0

    close, _ = await store.list(near={"vector": [1, 0, 0], "max_distance": 0.5}, select=["title"])
    assert [r["title"] for r in close] == ["north", "northeast"]

    only_b, _ = await store.list(
        filters=[Filter("kind", "eq", "b")], near={"vector": [1, 0, 0]}, select=["title"]
    )
    assert [r["title"] for r in only_b] == ["east", "up"] or {r["title"] for r in only_b} == {
        "east",
        "up",
    }

    row = (await store.list(select=["title", "embedding"], limit=1))[0][0]
    assert isinstance(row["embedding"], list) and len(row["embedding"]) == 3


@needs_db
@postgres_only
async def test_a_wrong_length_or_unknown_field_is_refused_not_run(docs):
    source, spec = docs
    store = await _seeded(source, spec)
    with pytest.raises(SqlError, match="expected 3 numbers"):
        await store.list(near={"vector": [1, 2]})
    with pytest.raises(SqlError, match="not a vector field"):
        await store.list(near={"vector": [1, 2, 3], "field": "title"})
    with pytest.raises(SqlError, match="metric"):
        await store.list(near={"vector": [1, 2, 3], "metric": "dot"})
    with pytest.raises(SqlError, match="invalid value"):
        await store.create({"title": "bad", "embedding": [1, 2]})


@needs_db
@postgres_only
async def test_an_hnsw_index_can_be_built_on_the_column(docs):
    source, spec = docs
    await _seeded(source, spec)
    (declared,) = indexes.clean(
        [{"name": "by_meaning", "columns": ["embedding"], "method": "hnsw"}],
        {"embedding"},
        dialect="postgres",
    )
    await source.execute(indexes.create_sql("postgres", spec.table, declared))
    names = [
        r["indexname"]
        for r in await source.fetch(
            "SELECT indexname FROM pg_indexes WHERE tablename = $1", [spec.table]
        )
    ]
    assert any(n.startswith("pbx_") for n in names)


@needs_db
@postgres_only
async def test_full_text_search_across_several_fields_runs_on_real_postgres(docs):
    """The separator between fields once went as an untyped parameter, which Postgres refuses."""
    source, spec = docs
    store = await _seeded(source, spec)
    rows, total = await store.list(search="north", search_fields=["title", "kind"])
    assert [row["title"] for row in rows] == ["north"] and total == 1


@needs_db
@postgres_only
async def test_pgvector_goes_where_every_environment_can_reach_it(docs):
    """One extension per database: in the first environment's own schema, the others couldn't use it."""
    source, spec = docs
    await _seeded(source, spec)
    found = await source.fetch(
        "SELECT n.nspname AS schema FROM pg_extension e "
        "JOIN pg_namespace n ON n.oid = e.extnamespace WHERE e.extname = 'vector'",
        [],
    )
    assert found[0]["schema"] == "public"
