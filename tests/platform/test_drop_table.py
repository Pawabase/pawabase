"""Dropping a table from the table editor's Settings tab: a plain table goes, an internal one is protected,
and one still backing a resource must have its definition removed first."""

from pawabase_server.core.clients import ServiceError

ENV = "/platform/v1/envs/development"


async def create_plain_table(api, name):
    # Straight on the database: the SQL editor no longer creates tables (a leftover table is what this tests).
    source = await (await api.platform.state("development")).source()
    await source.execute(f'CREATE TABLE "{name}" ("id" INTEGER PRIMARY KEY)')


async def tables(api):
    overview = await api.studio.get(f"{ENV}/database")
    return {t["name"] for t in overview["tables"]}


async def test_dropping_a_plain_table_removes_it(api):
    await create_plain_table(api, "scratch")
    assert "scratch" in await tables(api)
    await api.studio.delete(f"{ENV}/database/tables/scratch")
    assert "scratch" not in await tables(api)


async def test_an_unknown_table_is_refused(api):
    try:
        await api.studio.delete(f"{ENV}/database/tables/nope")
    except ServiceError as exc:
        assert exc.status == 404
    else:
        raise AssertionError("an unknown table was accepted")


async def test_an_internal_table_is_protected(api):
    try:
        await api.studio.delete(f"{ENV}/database/tables/pb_leases")
    except ServiceError as exc:
        assert exc.status == 403
    else:
        raise AssertionError("an internal table was accepted")


async def test_an_orphaned_parked_table_can_be_removed(api):
    await create_plain_table(api, "_pbm_12345678x_old_table")
    await api.studio.delete(f"{ENV}/database/tables/_pbm_12345678x_old_table")
    assert "_pbm_12345678x_old_table" not in await tables(api)


async def test_a_resource_backed_table_must_have_its_definition_removed_first(api):
    await api.studio.post(
        f"{ENV}/resources",
        json={"name": "widgets", "fields": [{"name": "label", "type": "string"}]},
    )
    await api.studio.post(f"{ENV}/resources/widgets/migrate")
    assert "widgets" in await tables(api)
    try:
        await api.studio.delete(f"{ENV}/database/tables/widgets")
    except ServiceError as exc:
        assert exc.status == 409 and "widgets" in str(exc.body)
    else:
        raise AssertionError("a resource-backed table was dropped directly")
    await api.studio.delete(f"{ENV}/resources/widgets")
    await api.studio.delete(f"{ENV}/database/tables/widgets")
    assert "widgets" not in await tables(api)


async def make_widgets(api, rows=2):
    await api.studio.post(
        f"{ENV}/resources",
        json={"name": "widgets", "fields": [{"name": "label", "type": "string", "indexed": True}]},
    )
    await api.studio.post(f"{ENV}/resources/widgets/migrate")
    source = await (await api.platform.state("development")).source()
    for n in range(rows):
        await source.execute(
            f'INSERT INTO "widgets" ("id", "label") VALUES (\'{n:026d}\', \'w{n}\')'
        )
    return source


async def resource_names(api):
    return {r["name"] for r in (await api.studio.get(f"{ENV}/resources"))["data"]}


async def test_deleting_a_table_removes_table_and_definition_and_keeps_them_recoverable(api):
    await make_widgets(api)
    with_confirm = await api.studio.post(
        f"{ENV}/resources/widgets/delete", json={"confirm": "widgets"}
    )
    assert with_confirm["deleted"] == "widgets"
    assert "widgets" not in await resource_names(api)
    assert "widgets" not in await tables(api)
    kept = (await api.studio.get(f"{ENV}/schema/deleted"))["data"]
    assert [(k["name"], k["rows"], k["columns"]) for k in kept] == [("widgets", 2, 1)]


async def test_delete_needs_the_table_name_typed(api):
    await make_widgets(api)
    try:
        await api.studio.post(f"{ENV}/resources/widgets/delete", json={"confirm": "nope"})
    except ServiceError as exc:
        assert exc.status == 422
    else:
        raise AssertionError("deleted without the confirmation")
    assert "widgets" in await resource_names(api)


async def test_restoring_brings_back_definition_rows_and_indexes(api):
    source = await make_widgets(api)
    await api.studio.post(f"{ENV}/resources/widgets/delete", json={"confirm": "widgets"})
    deleted = (await api.studio.get(f"{ENV}/schema/deleted"))["data"][0]
    restored = await api.studio.post(f"{ENV}/schema/deleted/{deleted['id']}/restore")
    assert restored["restored"] == "widgets"
    assert "widgets" in await resource_names(api)
    assert "widgets" in await tables(api)
    rows = await source.fetch('SELECT "label" FROM "widgets" ORDER BY "label"')
    assert [r["label"] for r in rows] == ["w0", "w1"]
    indexes = await source.fetch(
        "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'widgets'"
    )
    assert any("label" in i["name"] for i in indexes)
    assert (await api.studio.get(f"{ENV}/schema/deleted"))["data"] == []
    # and it can be deleted again
    await api.studio.post(f"{ENV}/resources/widgets/delete", json={"confirm": "widgets"})
    assert len((await api.studio.get(f"{ENV}/schema/deleted"))["data"]) == 1


async def test_restore_is_refused_while_the_name_is_taken(api):
    await make_widgets(api)
    await api.studio.post(f"{ENV}/resources/widgets/delete", json={"confirm": "widgets"})
    await api.studio.post(
        f"{ENV}/resources", json={"name": "widgets", "fields": [{"name": "x", "type": "string"}]}
    )
    deleted = (await api.studio.get(f"{ENV}/schema/deleted"))["data"][0]
    try:
        await api.studio.post(f"{ENV}/schema/deleted/{deleted['id']}/restore")
    except ServiceError as exc:
        assert exc.status == 422 and "widgets" in str(exc.body)
    else:
        raise AssertionError("restored over an existing table")


async def test_deleting_for_good_removes_the_kept_rows(api):
    await make_widgets(api)
    await api.studio.post(f"{ENV}/resources/widgets/delete", json={"confirm": "widgets"})
    deleted = (await api.studio.get(f"{ENV}/schema/deleted"))["data"][0]
    await api.studio.delete(f"{ENV}/schema/deleted/{deleted['id']}")
    assert (await api.studio.get(f"{ENV}/schema/deleted"))["data"] == []
    assert not any(t.startswith("_pbm_") and t.endswith("_widgets") for t in await tables(api))
    try:
        await api.studio.post(f"{ENV}/schema/deleted/{deleted['id']}/restore")
    except ServiceError as exc:
        assert exc.status == 422
    else:
        raise AssertionError("restored a table that was deleted for good")
