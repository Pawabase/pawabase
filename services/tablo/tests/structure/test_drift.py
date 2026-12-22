"""Drift: tables that no longer match their definitions are noticed, announced, and (when safe) migrated."""

import pytest
from tablo.structure import drift

ENV = "/rest/v1/manage"


@pytest.fixture
async def books(api):
    await api.studio.post(
        f"{ENV}/resources",
        json={
            "name": "books",
            "fields": [{"name": "title", "type": "string"}],
            "operations": {"list": {"enabled": True, "policy": "public"}},
            "provision_table": False,
            "apply_schema": False,
        },
    )
    drift.forget()
    return api


async def test_a_table_that_is_not_there_yet_is_reported_and_announced(books):
    seen = await books.studio.get(f"{ENV}/schema/drift?fresh=1")
    assert seen["missing"] == ["books"] and seen["drifted"] == 1 and seen["total"] == 1


async def test_healing_runs_the_safe_migrations_and_leaves_nothing_to_announce(books):
    result = await drift.heal(books.platform, actor="restore", origin="restore")
    assert result["migrated"] == ["books"] and result["in_sync"] == 1 and result["review"] == []
    assert (await drift.scan(books.platform, fresh=True))["drifted"] == 0


async def test_a_change_made_in_the_database_is_noticed_as_outside_change(books):
    await drift.heal(books.platform, actor="test", origin="studio")
    state = await books.platform.state()
    source = await state.source()
    await source.execute('ALTER TABLE "books" ADD COLUMN "shelf" text')
    drift.forget()
    seen = await drift.scan(books.platform)
    assert seen["external"] == ["books"]


def test_a_notification_names_the_tables_to_read_again():
    from tablo.structure import watch

    assert watch.tables_of('{"tag": "ALTER TABLE", "objects": [["table", "public.books"]]}') == {"books"}
    assert watch.tables_of('{"tag": "DROP TABLE", "objects": [["table", "public.books"], ["type", "public.books"], ["index", "public.i"]]}') == {"books"}
    assert watch.tables_of('{"tag": "CREATE INDEX", "objects": [["index", "public.i"]]}') is None
    assert watch.tables_of("not json") is None


async def test_the_scan_reads_only_what_changed_until_told(books):
    await drift.heal(books.platform, actor="test", origin="studio")
    first = await drift.scan(books.platform)
    assert first["in_sync"] == ["books"]
    state = await books.platform.state()
    await (await state.source()).execute('ALTER TABLE "books" ADD COLUMN "shelf" text')
    assert (await drift.scan(books.platform))["external"] == []  # kept: nothing has said the table changed
    drift.touch({"books"})
    assert (await drift.scan(books.platform))["external"] == ["books"]
