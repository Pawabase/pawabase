"""Adding to a number in one step (``resource.increment``): runs at the same moment all count, nothing else about a record changes."""

import asyncio

import pytest

from pawabase_server.core.clients import ServiceError

ENV = "/platform/v1/envs/development"

SECTIONS = {
    "name": "sections",
    "fields": [
        {"name": "title", "type": "string", "required": True},
        {"name": "enrolled", "type": "integer", "default": 0},
        {"name": "rating", "type": "number"},
    ],
}


def node(node_id, block, **config):
    return {"id": node_id, "data": {"block": block, "config": config}, "position": {"x": 0, "y": 0}}


def edge(source, target, handle=None):
    return {
        "id": f"{source}-{target}",
        "source": source,
        "target": target,
        **({"sourceHandle": handle} if handle else {}),
    }


ENROL = {
    "name": "enrol",
    "definition": {
        "nodes": [
            node("start", "trigger.manual"),
            node(
                "add",
                "resource.increment",
                resource="sections",
                id="{{ input.id }}",
                amounts={"enrolled": 1},
            ),
            node("gone", "control.noop"),
        ],
        "edges": [edge("start", "add"), edge("add", "gone", "missing")],
    },
}


@pytest.fixture
async def sections(api):
    await api.studio.post(f"{ENV}/resources", json=SECTIONS)
    await api.studio.post(f"{ENV}/resources/sections/migrate")
    await api.studio.post(f"{ENV}/flows", json=ENROL)
    return api


async def make_section(api, **fields):
    return await api.studio.post(
        f"{ENV}/resources/sections/records", json={"title": "Algebra", **fields}
    )


async def test_a_hundred_runs_at_once_all_count(sections):
    api = sections
    section = await make_section(api)
    runs = await asyncio.gather(
        *[
            api.studio.post(f"{ENV}/flows/enrol/run", json={"input": {"id": str(section["id"])}})
            for _ in range(100)
        ]
    )
    assert all(run["status"] == "succeeded" for run in runs)
    store = await (await api.platform.state("development")).store("sections")
    after = await store.get(section["id"])
    assert after["enrolled"] == 100 and after["title"] == "Algebra"


async def test_the_step_follows_missing_when_the_record_is_gone(sections):
    run = await sections.studio.post(
        f"{ENV}/flows/enrol/run", json={"input": {"id": "01JNOSUCHSECTION0000000000"}}
    )
    trace = {step["node"]: step for step in run["trace"]}
    assert trace["add"]["handle"] == "missing" and "gone" in trace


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


async def test_a_flow_without_amounts_is_a_configuration_error(sections):
    api = sections
    bad = {
        "name": "bad-add",
        "definition": {
            "nodes": [
                node("start", "trigger.manual"),
                node("add", "resource.increment", resource="sections", id="x", amounts={}),
            ],
            "edges": [edge("start", "add")],
        },
    }
    await api.studio.post(f"{ENV}/flows", json=bad)
    try:
        run = await api.studio.post(f"{ENV}/flows/bad-add/run", json={"input": {}})
    except ServiceError as error:  # a run that fails may answer with an error status
        run = error.body
    assert "amounts" in str(run)
