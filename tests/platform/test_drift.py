"""Drift: tables that no longer match their definitions are noticed, announced, and (when safe) migrated."""

import pytest

from pawabase_server.data import drift
from pawabase_server.observability.advisor import advise

ENV = "/platform/v1/envs/development"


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
    drift.forget("development")
    return api


def _titles(report):
    return [item["title"] for item in report["findings"] if item["area"] == "schema"]


async def test_a_table_that_is_not_there_yet_is_reported_and_announced(books):
    seen = await books.studio.get(f"{ENV}/schema/drift?fresh=1")
    assert seen["missing"] == ["books"] and seen["drifted"] == 1 and seen["total"] == 1
    report = await advise(books.platform, "development")
    assert _titles(report) == ["1 table needs a migration"]
    assert [f["page"] for f in report["findings"] if f["area"] == "schema"] == ["history"]


async def test_healing_runs_the_safe_migrations_and_leaves_nothing_to_announce(books):
    result = await drift.heal(books.platform, "development", actor="restore", origin="restore")
    assert result["migrated"] == ["books"] and result["in_sync"] == 1 and result["review"] == []
    assert (await drift.scan(books.platform, "development", fresh=True))["drifted"] == 0
    assert _titles(await advise(books.platform, "development")) == []


async def test_a_change_made_in_the_database_is_noticed_as_outside_change(books):
    await drift.heal(books.platform, "development", actor="test", origin="studio")
    state = await books.platform.state("development")
    source = await state.source()
    await source.execute('ALTER TABLE "books" ADD COLUMN "shelf" text')
    drift.forget("development")
    seen = await drift.scan(books.platform, "development")
    assert seen["external"] == ["books"]
    titles = _titles(await advise(books.platform, "development"))
    assert any("outside Pawabase" in title for title in titles)
