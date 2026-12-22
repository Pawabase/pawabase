"""A resource's table against its definition: drift, the history of changes, and rolling them back."""

import pytest
from tablo.engine.store import ResourceSpec
from tablo.structure import schema as schema_data

from tests.conftest import ServiceError

ENV = "/rest/v1/manage"
BOOKS = f"{ENV}/resources/books"


def definition(*fields):
    return {
        "name": "books",
        "fields": [{"name": n, "type": t} for n, t in fields],
        "operations": {"list": {"enabled": True, "policy": "public"}},
        "provision_table": False,  # these tests drive the manual path
        "apply_schema": False,
    }


@pytest.fixture
async def books(api):
    await api.studio.post(
        f"{ENV}/resources", json=definition(("title", "string"), ("pages", "integer"))
    )
    return api


async def schema(api):
    return await api.studio.get(f"{BOOKS}/schema")


async def rows(api):
    return (await api.studio.get(f"{BOOKS}/records"))["data"]


@pytest.mark.parametrize(
    ("dialect", "expected"),
    [
        (
            "postgres",
            'ALTER TABLE "books" ALTER COLUMN "pages" TYPE DOUBLE PRECISION USING "pages"::DOUBLE PRECISION',
        ),
        ("mysql", "ALTER TABLE `books` MODIFY COLUMN `pages` DOUBLE"),
    ],
)
def test_native_column_type_changes_do_not_create_a_parked_column(dialect, expected):
    spec = ResourceSpec(
        name="books", table="books", timestamps=False, fields=[{"name": "pages", "type": "number"}]
    )
    seen = schema_data.Observed(
        True, [{"name": "id", "type": "INTEGER"}, {"name": "pages", "type": "BIGINT"}], {}, []
    )

    change = schema_data.plan(dialect, spec, seen, "01h00000000000000000000000")[0]

    assert change.op == "retype_column"
    assert change.needs == []
    assert change.steps[0][0] == expected
    assert "_pbm_" not in " ".join(part for step in change.steps for part in step if part)


async def test_a_new_resource_has_no_table_until_it_is_applied(books):
    api = books
    report = await schema(api)
    assert report["state"] == "no_table" and report["changes"][0]["op"] == "create_table"
    assert (await api.studio.get(f"{ENV}/schema"))["pending"] == 1

    applied = await api.studio.post(f"{BOOKS}/schema/apply", json={})
    assert applied["applied"] and applied["migration"]["number"] == 1
    report = await schema(api)
    assert report["state"] == "in_sync" and report["changes"] == []
    nothing = await api.studio.post(f"{BOOKS}/schema/apply", json={})
    assert nothing["applied"] is False

    history = (await api.studio.get(f"{BOOKS}/migrations"))["data"]
    assert [(h["number"], h["status"], h["can_roll_back"]) for h in history] == [
        (1, "applied", True)
    ]


async def test_environment_migration_history_combines_every_resource(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(
        f"{ENV}/resources",
        json={"name": "authors", "fields": [{"name": "name", "type": "string"}]},
    )
    await api.studio.post(f"{ENV}/resources/authors/schema/apply", json={})

    history = (await api.studio.get(f"{ENV}/schema/migrations"))["data"]
    assert {(row["resource"], row["table"], row["number"]) for row in history} == {
        ("books", "books", 1),
        ("authors", "authors", 1),
    }
    assert all(row["created_at"] and row["summary"] for row in history)


async def test_dropping_a_resource_table_is_a_revertible_schema_migration(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(f"{BOOKS}/records", json={"title": "Dune", "pages": 412})

    dropped = await api.studio.post(f"{BOOKS}/schema/drop", json={"confirm": "books"})
    assert dropped["dropped"] == "books"
    assert (await schema(api))["state"] == "dropped"
    history = (await api.studio.get(f"{BOOKS}/migrations"))["data"]
    assert history[0]["changes"][0]["op"] == "drop_table"
    assert history[0]["can_roll_back"] is True

    await api.studio.post(f"{BOOKS}/migrations/{history[0]['id']}/rollback")
    assert (await schema(api))["state"] == "in_sync"
    assert await rows(api) == []  # reverting restores schema only; dropped rows stay gone


async def test_dropped_table_does_not_offer_a_new_create_table_migration(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(f"{BOOKS}/schema/drop", json={"confirm": "books"})

    report = await schema(api)
    assert report["state"] == "dropped"
    assert report["changes"] == []
    history = await api.studio.get(f"{ENV}/schema/migrations")
    assert history["pending"] == []


async def test_table_creation_can_record_an_applied_create_migration(api):
    created = await api.studio.post(
        f"{ENV}/resources",
        json={**definition(("title", "string")), "provision_table": True},
    )

    assert created["migration"]["number"] == 1
    report = await api.studio.get(f"{ENV}/resources/books/schema")
    assert report["state"] == "in_sync"
    history = await api.studio.get(f"{ENV}/resources/books/migrations")
    assert [(row["kind"], row["status"]) for row in history["data"]] == [("apply", "applied")]


async def test_environment_history_includes_unapplied_changes(books):
    api = books
    history = await api.studio.get(f"{ENV}/schema/migrations")
    assert history["data"] == []
    assert history["pending"][0]["resource"] == "books"
    assert history["pending"][0]["changes"][0]["op"] == "create_table"


async def test_studio_table_save_applies_and_records_schema_migration(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})

    await api.studio.put(
        BOOKS,
        json={
            **definition(("title", "string"), ("pages", "integer"), ("isbn", "string")),
            "apply_schema": True,
        },
    )

    report = await schema(api)
    assert report["state"] == "in_sync"
    history = (await api.studio.get(f"{BOOKS}/migrations"))["data"]
    assert history[0]["status"] == "applied"
    assert history[0]["changes"][0]["op"] == "add_column"


async def test_an_added_field_is_pending_and_can_be_rolled_back(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(f"{BOOKS}/records", json={"title": "Dune", "pages": 412})

    await api.studio.put(
        BOOKS, json=definition(("title", "string"), ("pages", "integer"), ("isbn", "string"))
    )
    report = await schema(api)
    assert report["state"] == "pending"
    assert [c["id"] for c in report["changes"]] == ["add_column:isbn"]

    applied = await api.studio.post(f"{BOOKS}/schema/apply", json={})
    assert applied["migration"]["number"] == 2
    await api.studio.patch(f"{BOOKS}/records/{(await rows(api))[0]['id']}", json={"isbn": "123"})
    assert (await rows(api))[0]["isbn"] == "123"

    # Only the newest migration can be undone.
    history = (await api.studio.get(f"{BOOKS}/migrations"))["data"]
    first, second = history[1], history[0]
    assert second["can_roll_back"] and not first["can_roll_back"]
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{BOOKS}/migrations/{first['id']}/rollback")
    assert refused.value.status == 422

    await api.studio.post(f"{BOOKS}/migrations/{second['id']}/rollback")
    row = (await rows(api))[0]
    assert row["title"] == "Dune" and "isbn" not in row  # the column is kept aside, not served
    assert (await schema(api))["state"] == "pending"  # the definition still has the field
    kept = (await schema(api))["retained"]
    assert [item["original"] for item in kept] == ["isbn"]

    history = (await api.studio.get(f"{BOOKS}/migrations"))["data"]
    assert [(h["kind"], h["status"]) for h in history] == [
        ("rollback", "applied"),
        ("apply", "rolled_back"),
        ("apply", "applied"),
    ]


async def test_renaming_a_column_uses_one_native_rename_migration(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(f"{BOOKS}/records", json={"title": "Dune", "pages": 412})

    await api.studio.put(BOOKS, json=definition(("title", "string"), ("length", "integer")))
    report = await schema(api)
    assert [change["id"] for change in report["changes"]] == ["rename_column:length"]
    assert report["changes"][0]["sql"] == ['ALTER TABLE "books" RENAME COLUMN "pages" TO "length"']

    await api.studio.post(f"{BOOKS}/schema/apply", json={"changes": ["rename_column:length"]})
    assert (await rows(api))[0]["length"] == 412
    migration = (await api.studio.get(f"{BOOKS}/migrations"))["data"][0]
    assert migration["up"] == ['ALTER TABLE "books" RENAME COLUMN "pages" TO "length"']
    assert "_pbm_" not in " ".join(migration["up"] + migration["down"])


async def test_a_rolled_back_table_creation_can_restore_the_parked_table(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(f"{BOOKS}/records", json={"title": "Dune", "pages": 412})
    migration = (await api.studio.get(f"{BOOKS}/migrations"))["data"][0]

    await api.studio.post(f"{BOOKS}/migrations/{migration['id']}/rollback")
    assert (await schema(api))["state"] == "no_table"
    parked = (await api.studio.get(f"{ENV}/database"))["tables"]
    assert any(item["name"].startswith("_pbm_") for item in parked)

    restored = await api.studio.post(f"{BOOKS}/migrations/{migration['id']}/restore")
    assert restored["restored"] == migration["id"]
    assert (await schema(api))["state"] == "in_sync"
    assert (await rows(api))[0]["title"] == "Dune"


async def test_removing_or_retyping_a_field_keeps_the_values_until_purged(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(f"{BOOKS}/records", json={"title": "Dune", "pages": 412})

    await api.studio.put(BOOKS, json=definition(("title", "text"), ("pages", "string")))
    report = await schema(api)
    assert report["state"] == "review"  # nothing here only adds
    assert [c["id"] for c in report["changes"]] == ["retype_column:pages"]

    # Changes that rewrite values are not applied by default, and need the resource's name.
    assert (await api.studio.post(f"{BOOKS}/schema/apply", json={}))["applied"] is False
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{BOOKS}/schema/apply", json={"changes": ["retype_column:pages"]})
    assert refused.value.status == 422
    await api.studio.post(
        f"{BOOKS}/schema/apply", json={"changes": ["retype_column:pages"], "confirm": "books"}
    )
    assert (await rows(api))[0]["pages"] == "412"
    assert (await schema(api))["state"] == "in_sync"

    migration = (await api.studio.get(f"{BOOKS}/migrations"))["data"][0]
    await api.studio.post(f"{BOOKS}/migrations/{migration['id']}/rollback")
    assert (await rows(api))[0]["pages"] == 412  # the original values came back

    # Drop a field, apply, then purge: the rollback is gone with the data.
    await api.studio.put(BOOKS, json=definition(("title", "text")))
    dropped = [c["id"] for c in (await schema(api))["changes"]]
    assert "drop_column:pages" in dropped
    await api.studio.post(
        f"{BOOKS}/schema/apply", json={"changes": ["drop_column:pages"], "confirm": "books"}
    )
    assert "pages" not in (await rows(api))[0]
    purged = await api.studio.post(f"{BOOKS}/schema/purge", json={"confirm": "books"})
    assert purged["removed"]
    latest = (await api.studio.get(f"{BOOKS}/migrations"))["data"][0]
    assert not latest["can_roll_back"] and "purged" in latest["cannot_roll_back"]


async def test_a_change_that_fails_is_undone_and_recorded(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(f"{BOOKS}/records", json={"title": "Dune", "pages": 412})
    await api.studio.put(
        BOOKS, json=definition(("title", "string"), ("pages", "integer"), ("x", "string"))
    )
    source = await (await api.platform.state()).source()
    original = source.execute

    async def failing(sql, params=None):
        if "ADD COLUMN" in sql:
            raise RuntimeError("disk full")
        return await original(sql, params)

    source.execute = failing
    try:
        with pytest.raises(ServiceError):
            await api.studio.post(f"{BOOKS}/schema/apply", json={})
    finally:
        source.execute = original
    history = (await api.studio.get(f"{BOOKS}/migrations"))["data"]
    assert history[0]["status"] == "failed" and "disk full" in history[0]["error"]
    assert (await rows(api))[0]["title"] == "Dune"


async def test_changes_made_outside_pawabase_are_noticed_and_can_be_adopted(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    assert (await schema(api))["external"] == []
    source = await (await api.platform.state()).source()

    await source.execute('ALTER TABLE "books" ADD COLUMN "rating" INTEGER')
    report = await schema(api)
    assert report["state"] == "external"
    assert [(c["kind"], c["column"], c["field_type"]) for c in report["external"]] == [
        ("added", "rating", "integer")
    ]
    assert [f["name"] for f in report["proposal"]] == ["title", "pages", "rating"]

    # A rename is one change, not a drop and an add.
    await source.execute('ALTER TABLE "books" RENAME COLUMN "pages" TO "page_count"')
    kinds = {(c["kind"], c["column"]) for c in (await schema(api))["external"]}
    assert ("renamed", "page_count") in kinds and ("added", "rating") in kinds

    # Follow the table: update the definition (what Studio does), then acknowledge.
    proposal = (await schema(api))["proposal"]
    await api.studio.put(BOOKS, json={**definition(), "fields": proposal})
    await api.studio.post(f"{BOOKS}/schema/acknowledge", json={})
    report = await schema(api)
    assert report["external"] == [] and report["state"] == "in_sync"
    assert [f["name"] for f in report["proposal"] or []] == []
    history = (await api.studio.get(f"{BOOKS}/migrations"))["data"]
    assert history[0]["kind"] == "external" and not history[0]["can_roll_back"]


async def test_a_table_nobody_defined_can_become_a_resource(api):
    source = await (await api.platform.state()).source()
    await source.execute(
        'CREATE TABLE "legacy_orders" ("id" CHAR(26) PRIMARY KEY, "total" REAL, '
        '"paid" INTEGER, "note" TEXT, "created_at" TEXT, "updated_at" TEXT)'
    )
    listed = (await api.studio.get(f"{ENV}/schema/tables"))["data"]
    table = next(item for item in listed if item["table"] == "legacy_orders")
    definition_ = table["definition"]
    assert definition_["primary_key"] == "id" and definition_["id_type"] == "ulid"
    assert definition_["timestamps"] is True
    assert [f["name"] for f in definition_["fields_"]] == ["total", "paid", "note"]

    await api.studio.post(
        f"{ENV}/resources",
        json={
            "name": "legacy_orders",
            "table": "legacy_orders",
            "primary_key": "id",
            "id_type": "ulid",
            "timestamps": True,
            "fields": definition_["fields_"],
        },
    )
    path = f"{ENV}/resources/legacy_orders"
    await api.studio.post(f"{path}/schema/acknowledge", json={"note": "Imported from the table"})
    report = await api.studio.get(f"{path}/schema")
    assert report["state"] == "in_sync" and report["external"] == []
    assert all(
        t["table"] != "legacy_orders"
        for t in (await api.studio.get(f"{ENV}/schema/tables"))["data"]
    )


async def test_a_table_keyed_by_integers_is_explained_not_imported(api):
    source = await (await api.platform.state()).source()
    await source.execute(
        'CREATE TABLE "old_things" ("id" INTEGER PRIMARY KEY, "name" TEXT)'
    )
    listed = (await api.studio.get(f"{ENV}/schema/tables"))["data"]
    table = next(item for item in listed if item["table"] == "old_things")
    assert table["definition"] is None and "ULID or a UUID" in table["problem"]


def with_field(**extra):
    spec = definition(("title", "string"), ("pages", "integer"))
    spec["fields"].append({"name": "isbn", "type": "string", **extra})
    return spec


async def test_a_required_column_with_a_default_fills_the_rows_already_there(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(f"{BOOKS}/records", json={"title": "Dune", "pages": 412})

    await api.studio.put(BOOKS, json=with_field(required=True, default="unknown"))
    applied = await api.studio.post(f"{BOOKS}/schema/apply", json={})

    assert applied["applied"]
    assert (await rows(api))[0]["isbn"] == "unknown"


async def test_a_required_column_without_a_default_is_refused_when_the_table_has_rows(books):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(f"{BOOKS}/records", json={"title": "Dune", "pages": 412})

    await api.studio.put(BOOKS, json=with_field(required=True))
    report = await schema(api)
    assert "already has rows" in report["changes"][0]["blocked"]

    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{BOOKS}/schema/apply", json={})
    assert refused.value.status == 422
    assert "default" in str(refused.value)
    assert "isbn" not in (await rows(api))[0]


async def test_a_required_column_is_fine_on_an_empty_table_and_an_optional_one_on_a_full_table(
    books,
):
    api = books
    await api.studio.post(f"{BOOKS}/schema/apply", json={})

    await api.studio.put(BOOKS, json=with_field(required=True))
    assert (await schema(api))["changes"][0].get("blocked") is None

    await api.studio.post(f"{BOOKS}/schema/apply", json={})
    await api.studio.post(f"{BOOKS}/records", json={"title": "Dune", "pages": 412, "isbn": "1"})
    fields = [*with_field(required=True)["fields"], {"name": "note", "type": "string"}]
    await api.studio.put(BOOKS, json={**with_field(required=True), "fields": fields})
    assert (await schema(api))["changes"][0].get("blocked") is None


# ── saving is enough: the table follows, the history records it, and a revert puts the definition back ──


def saved(*fields):
    """What the Studio sends: nothing about migrating."""
    return {"name": "books", "fields": [{"name": n, "type": t} for n, t in fields], "operations": {"list": {"enabled": True, "policy": "public"}}}


async def test_saving_changes_the_table_and_writes_the_history(api):
    created = await api.studio.post(f"{ENV}/resources", json=saved(("title", "string")))
    assert created["migration"]["number"] == 1
    updated = await api.studio.put(BOOKS, json=saved(("title", "string"), ("isbn", "string")))
    assert updated["migration"]["number"] == 2
    assert (await schema(api))["state"] == "in_sync"
    history = (await api.studio.get(f"{BOOKS}/migrations"))["data"]
    assert history[0]["restores_definition"] and history[0]["changes"][0]["op"] == "add_column"


async def test_a_save_that_would_delete_data_asks_first_and_changes_nothing(api):
    await api.studio.post(f"{ENV}/resources", json=saved(("title", "string"), ("isbn", "string")))
    with pytest.raises(ServiceError) as refused:
        await api.studio.put(BOOKS, json=saved(("title", "string")))
    assert refused.value.status == 409
    assert "isbn" in [f["name"] for f in (await api.studio.get(BOOKS))["fields"]]  # not saved
    assert (await schema(api))["state"] == "in_sync"
    done = await api.studio.put(BOOKS, json={**saved(("title", "string")), "confirm": "books"})
    assert done["migration"]["number"] == 2


async def test_reverting_a_change_puts_the_definition_back_with_the_table(api):
    await api.studio.post(f"{ENV}/resources", json=saved(("title", "string")))
    await api.studio.put(BOOKS, json=saved(("title", "string"), ("isbn", "string")))
    latest = (await api.studio.get(f"{BOOKS}/migrations"))["data"][0]
    await api.studio.post(f"{BOOKS}/migrations/{latest['id']}/rollback")
    assert [f["name"] for f in (await api.studio.get(BOOKS))["fields"]] == ["title"]
    assert (await schema(api))["state"] == "in_sync"
