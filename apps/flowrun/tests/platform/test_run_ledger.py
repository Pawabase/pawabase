"""Runs are counted and written to the history together, a moment after their callers were answered."""

import asyncio

import pytest

from flowrun.definitions.models import UsageCounter
from flowrun.flows.execution import run_flow
from flowrun.flows.models import Flow, FlowRun
from flowrun.platform.errors import FlowError
from flowrun.platform.limits import period

HELLO = {
    "nodes": [{"id": "start", "data": {"block": "trigger.http", "config": {}}}, {"id": "reply", "data": {"block": "response.return", "config": {"body": {"hi": "{{ input.name }}"}}}}],
    "edges": [{"source": "start", "target": "reply"}],
}


async def counted(api):
    row = await UsageCounter.get_or_none(project_id=api.settings.project_ref, metric="flow_runs", period=period())
    return row.value if row else 0


@pytest.fixture
async def hello(api):
    await Flow.create(name="hello", definition=HELLO)
    api.platform.forget()
    api.platform.ledger.delay = 0.2
    return api.platform


async def test_many_runs_are_one_write_and_none_is_lost(api, hello, monkeypatch):
    writes = []
    bulk_create = FlowRun.bulk_create.__func__

    async def counting(cls, rows, **kwargs):
        writes.append(len(rows))
        return await bulk_create(cls, rows, **kwargs)

    monkeypatch.setattr(FlowRun, "bulk_create", classmethod(counting))
    state, before = await hello.state(), await counted(api)
    runs = await asyncio.gather(*(run_flow(hello, state, "hello", {"name": n}, trigger="http") for n in range(40)))
    assert [run.result() for run in runs] == [{"hi": n} for n in range(40)]
    assert writes == []  # everyone was answered before anything was written
    await asyncio.sleep(0.5)
    assert writes == [40]
    assert {row.id for row in await FlowRun.filter(flow="hello")} == {run.id for run in runs}
    assert await counted(api) == before + 40


async def test_a_month_s_allowance_holds_for_runs_not_written_yet(api, hello, monkeypatch):
    state = await hello.state()
    allowed = await counted(api) + 5
    monkeypatch.setattr(state, "limit", lambda name: allowed)
    found = [await asyncio.gather(run_flow(hello, state, "hello", {}, trigger="http"), return_exceptions=True) for _ in range(8)]
    assert [isinstance(answer, FlowError) for [answer] in found] == [False] * 5 + [True] * 3


async def test_stopping_writes_what_is_waiting_and_one_bad_row_does_not_cost_the_others(api, hello):
    hello.ledger.delay = 60
    state = await hello.state()
    good = await run_flow(hello, state, "hello", {"name": "ada"}, trigger="http")
    await hello.ledger.record(id="x" * 40, flow="hello", trigger="http", status="succeeded")  # longer than an id may be
    await hello.ledger.flush()
    assert [row.id for row in await FlowRun.filter(flow="hello")] == [good.id]
