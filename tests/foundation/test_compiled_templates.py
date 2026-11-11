"""Compiled templates and flow plans compute exactly what rendering on every run computes."""

import copy

import pytest

from pawabase_server.core.templating import compile_value, render
from pawabase_server.flows.engine import FlowPlan, FlowRun

STATE = {
    "input": {
        "id": 42,
        "amount": "99.5",
        "name": "ada",
        "items": [1, 2, 3],
        "empty": "",
        "nested": {"a": {"b": [10, {"c": "deep"}]}},
    },
    "auth": {"user_id": "u1", "roles": ["admin"]},
    "vars": {"n": None, "flag": False, "zero": 0},
    "steps": {"load": {"output": {"rows": [{"id": 1}, {"id": 2}]}}},
}

CASES = [
    "plain text",
    "",
    "{{ input.id }}",
    "{{input.items}}",
    "{{ input.nested }}",
    "{{ input.nested.a.b.1.c }}",
    "{{ missing.path }}",
    "{{ input.amount | float }}",
    '{{ input.empty | default:"anon" }}',
    "{{ vars.n | default:42 }}",
    "{{ input.name | upper }}",
    "{{ input.items | length }}",
    "{{ input.items | first }}",
    "{{ input.nested | keys }}",
    "{{ input.items | json }}",
    "Order {{ input.id }} for {{ input.name | upper }}!",
    "{{ input.id }}{{ input.name }}",
    "a {{ vars.n }} b {{ vars.flag }} c {{ vars.zero }} d",
    "list {{ input.items }} map {{ input.nested.a }}",
    "{{ a }} · {{ b }}",
    "{{ broken",
    "no close }} here {{ input.id }}",
    42,
    3.5,
    None,
    True,
    ["{{ input.id }}", "x", 1, ["{{ input.name }}"]],
    {
        "id": "{{ input.id }}",
        "deep": {"rows": "{{ steps.load.output.rows }}", "tags": ["a", "{{ auth.user_id }}"]},
        "n": 7,
    },
]


@pytest.mark.parametrize("value", CASES, ids=[repr(c)[:40] for c in CASES])
def test_a_compiled_value_renders_what_render_does(value):
    assert compile_value(value)(STATE) == render(value, STATE)


@pytest.mark.parametrize("value", CASES, ids=[repr(c)[:40] for c in CASES])
def test_a_copy_without_templates_equals_a_deep_copy(value):
    assert compile_value(value, templates=False)(STATE) == copy.deepcopy(value)


def test_each_call_returns_fresh_containers():
    value = {"rows": "{{ steps.load.output.rows }}", "static": {"tags": ["a", "b"]}}
    compiled = compile_value(value)
    first = compiled(STATE)
    first["static"]["tags"].append("changed")
    first["extra"] = True
    assert compiled(STATE) == {"rows": [{"id": 1}, {"id": 2}], "static": {"tags": ["a", "b"]}}
    raw = compile_value(value, templates=False)
    copied = raw(STATE)
    copied["static"]["tags"].clear()
    assert raw(STATE)["static"]["tags"] == ["a", "b"]
    assert value["static"]["tags"] == ["a", "b"]


FLOW = {
    "nodes": [
        {"id": "start", "data": {"block": "trigger.http", "config": {}}},
        {
            "id": "vars",
            "data": {
                "block": "control.set",
                "config": {
                    "values": {
                        "total": "{{ input.amount | float }}",
                        "label": "Order {{ input.id }}",
                    }
                },
            },
        },
        {
            "id": "check",
            "data": {"block": "control.if", "config": {"condition": {"gt": ["$vars.total", 50]}}},
        },
        {
            "id": "big",
            "data": {
                "block": "transform.template",
                "config": {"template": {"size": "big", "label": "{{ vars.label }}"}},
            },
        },
        {
            "id": "small",
            "data": {"block": "transform.template", "config": {"template": {"size": "small"}}},
        },
        {
            "id": "reply",
            "data": {
                "block": "response.return",
                "config": {
                    "status": 200,
                    "body": {"label": "{{ vars.label }}", "shape": "{{ steps.big.output }}"},
                },
            },
        },
    ],
    "edges": [
        {"source": "start", "target": "vars"},
        {"source": "vars", "target": "check"},
        {"source": "check", "sourceHandle": "true", "target": "big"},
        {"source": "check", "sourceHandle": "false", "target": "small"},
        {"source": "big", "target": "reply"},
        {"source": "small", "target": "reply"},
    ],
}


@pytest.mark.parametrize("amount", ["99.5", "10"])
async def test_a_kept_plan_runs_a_flow_like_a_one_off_run(amount):
    plan = FlowPlan(FLOW)
    one_off = FlowRun(FLOW, input={"id": 7, "amount": amount})
    await one_off.execute()
    for _ in range(3):  # the same plan, run after run
        kept = FlowRun(FLOW, input={"id": 7, "amount": amount}, plan=plan)
        await kept.execute()
        assert kept.result() == one_off.result()
        assert [(s.node, s.handle, s.output) for s in kept.steps] == [
            (s.node, s.handle, s.output) for s in one_off.steps
        ]
    assert FLOW["nodes"][3]["data"]["config"] == {
        "template": {"size": "big", "label": "{{ vars.label }}"}
    }
