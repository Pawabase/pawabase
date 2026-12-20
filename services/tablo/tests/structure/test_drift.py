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
