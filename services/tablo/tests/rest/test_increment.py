"""Adding to a number in one step (``resource.increment``): runs at the same moment all count, nothing else about a record changes."""

import asyncio

import pytest

ENV = "/platform/v1/envs/development"

SECTIONS = {
    "name": "sections",
    "fields": [
        {"name": "title", "type": "string", "required": True},
        {"name": "enrolled", "type": "integer", "default": 0},
        {"name": "rating", "type": "number"},
    ],
}


@pytest.fixture
async def sections(api):
    await api.studio.post(f"{ENV}/resources", json=SECTIONS)
    await api.studio.post(f"{ENV}/resources/sections/migrate")
    return api


async def make_section(api, **fields):
    return await api.studio.post(
        f"{ENV}/resources/sections/records", json={"title": "Algebra", **fields}
    )


async def test_a_hundred_runs_at_once_all_count(sections):
    api = sections
    section = await make_section(api)
    store = await (await api.platform.state("development")).store("sections")
    await asyncio.gather(*[store.increment(section["id"], {"enrolled": 1}) for _ in range(100)])
    after = await store.get(section["id"])
    assert after["enrolled"] == 100 and after["title"] == "Algebra"


async def test_store_increment_adds_subtracts_starts_from_empty_and_refuses_what_is_not_a_number(
    sections,
):
    api = sections
    state = await api.platform.state("development")
    store = await state.store("sections")
    section = await make_section(api, enrolled=5)
    record = await store.increment(section["id"], {"enrolled": -2, "rating": 1.5})
    assert record["enrolled"] == 3 and record["rating"] == 1.5  # an empty number starts from zero
    for amounts, words in (
        ({"title": 1}, "not a number"),
        ({"nope": 1}, "no field"),
        ({"enrolled": 1.5}, "whole numbers"),
        ({"enrolled": "1"}, "must be a number"),
        ({"enrolled": True}, "must be a number"),
        ({}, "at least one"),
    ):
        with pytest.raises(Exception, match=words):
            await store.increment(section["id"], amounts)
    assert await store.increment("01JNOSUCHSECTION0000000000", {"enrolled": 1}) is None
