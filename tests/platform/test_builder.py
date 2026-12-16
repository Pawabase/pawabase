"""The builder: its tools make real changes through the management API, in Ask, Auto and Plan modes, and a change can be undone.

The model is scripted (pydantic_ai's FunctionModel), so these run without Groq.
"""

import json

import pytest
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from pawabase_server.builder import agent as builder
from pawabase_server.builder import runner
from pawabase_server.core.clients import ServiceError
from pawabase_server.db.models import BuilderSession
from tests.platform.test_plan_limits import plan

ENV = "/platform/v1/envs/development"

TASKS = {
    "kind": "resources",
    "action": "create",
    "name": "tasks",
    "definition": {
        "fields": [
            {"name": "title", "type": "string", "required": True},
            {"name": "done", "type": "boolean", "default": False},
        ],
        "operations": {"list": {"enabled": True, "policy": "authenticated"}},
    },
}


def scripted(calls):
    """A model that makes each of *calls* in turn (``(tool, args)``), then answers in words. It also records what it was told."""
    seen = []

    def respond(messages, info):
        seen.append([t.name for t in info.function_tools])
        returns = [
            p for m in messages for p in getattr(m, "parts", []) if isinstance(p, ToolReturnPart)
        ]
        step = len(returns)
        if step < len(calls):
            tool, args = calls[step]
            return ModelResponse(
                parts=[ToolCallPart(tool_name=tool, args=args, tool_call_id=f"call-{step}")]
            )
        return ModelResponse(parts=[TextPart("Built a tasks table at /rest/v1/tasks.")])

    async def stream(messages, info):
        response = respond(messages, info)
        for part in response.parts:
            if isinstance(part, TextPart):
                yield part.content
            else:
                yield {
                    0: DeltaToolCall(
                        name=part.tool_name,
                        json_args=json.dumps(part.args),
                        tool_call_id=part.tool_call_id,
                    )
                }

    return FunctionModel(respond, stream_function=stream), seen


@pytest.fixture
def builder_on(api, monkeypatch):
    api.platform.settings.builder_groq_key = "test"
    api.platform.settings.builder_enabled = True
    return monkeypatch


def use(monkeypatch, model):
    monkeypatch.setattr(builder, "model", lambda platform: model)


async def new_session(api, mode="ask"):
    return await BuilderSession.create(env="development", mode=mode)


async def test_auto_mode_makes_the_changes_and_records_them(api, builder_on):
    model, seen = scripted(
        [("look", {}), ("change", {"summary": "A task list", "changes": [TASKS]})]
    )
    use(builder_on, model)
    session = await runner.send(
        api.platform, await new_session(api), "a todo app", "auto", background=False
    )
    assert session.status == "idle", session.error
    resource = await api.studio.get(f"{ENV}/resources/tasks")
    assert [f["name"] for f in resource["fields"]][:2] == ["title", "done"]
    [made] = session.changes
    assert made["ok"] and made["action"] == "create" and made["before"] is None
    assert "+ title (string, required)" in made["lines"]
    kinds = [e["type"] for e in session.events]
    assert kinds[0] == "user" and "step" in kinds and "change" in kinds and kinds[-1] == "assistant"
    assert "change" in seen[0]
    # the table is really there: the migrate ran
    table = await api.studio.get(f"{ENV}/resources/tasks/schema")
    assert table["exists"] and table["state"] == "in_sync"


async def test_ask_mode_waits_for_a_yes_and_a_no_changes_nothing(api, builder_on):
    model, _ = scripted([("change", {"summary": "A task list", "changes": [TASKS]})])
    use(builder_on, model)
    session = await runner.send(
        api.platform, await new_session(api), "a todo app", "ask", background=False
    )
    assert session.status == "waiting" and session.changes == []
    [batch] = session.pending
    assert (
        batch["summary"] == "A task list"
        and batch["changes"][0]["lines"][0] == "+ title (string, required)"
    )
    declined = await runner.decide(api.platform, session, {batch["id"]: False}, background=False)
    assert declined.status == "idle" and declined.changes == []
    with pytest.raises(ServiceError):
        await api.studio.get(f"{ENV}/resources/tasks")


async def test_ask_mode_makes_the_changes_once_approved(api, builder_on):
    model, _ = scripted([("change", {"summary": "A task list", "changes": [TASKS]})])
    use(builder_on, model)
    session = await runner.send(
        api.platform, await new_session(api), "a todo app", "ask", background=False
    )
    done = await runner.decide(
        api.platform, session, {session.pending[0]["id"]: True}, background=False
    )
    assert done.status == "idle" and [c["name"] for c in done.changes] == ["tasks"]
    assert (await api.studio.get(f"{ENV}/resources/tasks"))["name"] == "tasks"


async def test_plan_mode_cannot_change_anything(api, builder_on):
    model, seen = scripted([])
    use(builder_on, model)
    session = await runner.send(
        api.platform, await new_session(api), "plan a todo app", "plan", background=False
    )
    assert (
        session.status == "idle"
        and "change" not in seen[0]
        and {"look", "read", "guide"} <= set(seen[0])
    )


async def test_a_failed_change_goes_back_to_the_model_with_the_reason(api, builder_on):
    bad = {**TASKS, "definition": {"fields": [{"name": "1bad", "type": "string"}]}}
    model, _ = scripted([("change", {"summary": "bad", "changes": [bad]})])
    use(builder_on, model)
    session = await runner.send(api.platform, await new_session(api), "x", "auto", background=False)
    [made] = session.changes
    assert not made["ok"] and made["error"] and made["lines"] == [made["error"]]


async def test_undo_puts_a_change_back(api, builder_on):
    model, _ = scripted([("change", {"summary": "A task list", "changes": [TASKS]})])
    use(builder_on, model)
    session = await runner.send(
        api.platform, await new_session(api), "a todo app", "auto", background=False
    )
    change_id = session.changes[0]["id"]
    result = await runner.undo(api.platform, session, change_id)
    assert result["ok"]
    with pytest.raises(ServiceError):
        await api.studio.get(f"{ENV}/resources/tasks")
    row = await BuilderSession.get(id=session.id)
    assert row.changes[0]["undone"] and row.events[-1]["type"] == "undone"
    with pytest.raises(runner.BuilderError):
        await runner.undo(api.platform, row, change_id)


async def test_the_routes_and_a_server_without_a_key(api, builder_on):
    model, _ = scripted([])
    use(builder_on, model)
    listing = await api.studio.get(f"{ENV}/builder")
    assert listing["available"] is True
    api.platform.settings.builder_groq_key = ""
    assert (await api.studio.get(f"{ENV}/builder"))["available"] is False
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{ENV}/builder/sessions", json={"message": "hi"})
    assert getattr(refused.value, "status", None) == 503


async def test_until_it_is_switched_on_the_builder_is_still_in_development(api, builder_on):
    api.platform.settings.builder_enabled = False
    listing = await api.studio.get(f"{ENV}/builder")
    assert listing["available"] is False and listing["in_development"] is True
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{ENV}/builder/sessions", json={"message": "hi"})
    assert getattr(refused.value, "status", None) == 503
    assert "still in development" in str(refused.value)


async def test_overview_is_short(api):
    await api.studio.post(
        f"{ENV}/resources",
        json={
            "name": "posts",
            "fields": [{"name": "title", "type": "string", "required": True}],
            "operations": {"list": {"enabled": True, "policy": "public"}},
        },
    )
    text = await builder.overview(builder.client(api.platform), "development")
    assert "table posts: title (string, required) | api list:public" in text


async def test_a_busy_ai_is_waited_for_and_the_run_carries_on(api, builder_on):
    model, _ = scripted([("look", {}), ("change", {"summary": "A task list", "changes": [TASKS]})])
    calls = {"n": 0}
    inner = model.stream_function

    async def flaky(messages, info):
        calls["n"] += 1
        if calls["n"] == 2:  # after the first tool: the minute's tokens are spent
            raise ModelHTTPError(
                429, "groq", {"error": {"message": "Rate limit reached. Please try again in 10ms."}}
            )
        async for chunk in inner(messages, info):
            yield chunk

    model.stream_function = flaky
    use(builder_on, model)
    session = await runner.send(
        api.platform, await new_session(api), "a todo app", "auto", background=False
    )
    assert session.status == "idle", session.error
    assert any(e["type"] == "step" and e["text"].startswith("Waiting") for e in session.events)
    assert [c["name"] for c in session.changes] == ["tasks"]


async def test_a_change_without_a_definition_is_sent_back_before_anyone_is_asked(api, builder_on):
    empty = {"kind": "routes", "action": "create", "name": "publish"}
    model, _ = scripted([("change", {"summary": "a route", "changes": [empty]})])
    use(builder_on, model)
    session = await runner.send(api.platform, await new_session(api), "x", "ask", background=False)
    # pydantic_ai returned the validation error to the model, which then answered: nothing waited, nothing ran
    assert session.status == "idle" and session.pending == [] and session.changes == []


def test_common_slips_are_mended_before_the_server_sees_them():
    assert builder.tidy("flows", {"nodes": [1], "edges": []}) == {
        "definition": {"nodes": [1], "edges": []}
    }
    assert builder.tidy("routes", {"flow": "pay", "path": "/p"}) == {"handler": "pay", "path": "/p"}
    assert (
        builder.unresolved(
            [
                {"kind": "flows", "name": "a", "ok": False},
                {"kind": "flows", "name": "a", "ok": True},
            ]
        )
        == []
    )
    assert len(builder.unresolved([{"kind": "flows", "name": "a", "ok": False}])) == 1


async def test_a_route_is_found_by_its_name_and_changed_by_its_id(api):
    api_ = builder.client(api.platform)
    flow = {
        "kind": "flows",
        "action": "create",
        "name": "pay",
        "definition": {
            "nodes": [
                {
                    "id": "s",
                    "data": {"block": "trigger.http", "config": {"method": "POST", "path": "/pay"}},
                    "position": {"x": 0, "y": 0},
                },
                {
                    "id": "r",
                    "data": {"block": "response.return", "config": {"status": 200}},
                    "position": {"x": 0, "y": 0},
                },
            ],
            "edges": [{"id": "s-r", "source": "s", "target": "r"}],
        },
    }
    assert (await builder.apply(api_, "development", flow))["ok"]
    route = {
        "kind": "routes",
        "action": "create",
        "name": "pay_route",
        "definition": {"method": "POST", "path": "/pay", "flow": "pay"},
    }
    made = await builder.apply(api_, "development", route)
    assert (
        made["ok"] and made["after"]["handler"] == "pay" and made["lines"] == ["POST /pay runs pay"]
    )
    changed = await builder.apply(
        api_,
        "development",
        {
            "kind": "routes",
            "action": "update",
            "name": "pay_route",
            "definition": {"policy": "authenticated"},
        },
    )
    assert changed["ok"] and changed["after"]["policy"] == "authenticated"
    assert (await builder.undo(api_, "development", changed))["after"]["policy"] is None


def test_a_flow_that_fans_out_or_ignores_missing_is_warned_about():
    graph = {
        "definition": {
            "nodes": [{"id": "s"}, {"id": "a", "data": {"block": "resource.get"}}, {"id": "b"}],
            "edges": [{"source": "s", "target": "a"}, {"source": "s", "target": "b"}],
        }
    }
    warnings = builder.flow_warnings(graph)
    assert any("s leads to a, b" in w for w in warnings) and any(
        "a (resource.get) has no edge for missing" in w for w in warnings
    )
    line = {
        "definition": {
            "nodes": [{"id": "s"}, {"id": "b"}],
            "edges": [{"source": "s", "target": "b"}],
        }
    }
    assert builder.flow_warnings(line) == []


async def test_a_message_while_changes_wait_declines_them_and_carries_on(api, builder_on):
    model, _ = scripted([("change", {"summary": "A task list", "changes": [TASKS]})])
    use(builder_on, model)
    session = await runner.send(
        api.platform, await new_session(api), "a todo app", "ask", background=False
    )
    assert session.status == "waiting"
    after = await runner.send(
        api.platform, session, "call it todos instead", "ask", background=False
    )
    assert after.changes == []
    kinds = [e["type"] for e in after.events]
    assert kinds.count("user") == 2 and "decision" in kinds


def busy(model, every):
    """Make *model* refuse every *every*-th request with Groq's per-minute limit."""
    calls = {"n": 0}
    inner = model.stream_function

    async def flaky(messages, info):
        calls["n"] += 1
        if calls["n"] % every == 0:
            raise ModelHTTPError(
                429, "groq", {"error": {"message": "Rate limit reached. Please try again in 10ms."}}
            )
        async for chunk in inner(messages, info):
            yield chunk

    model.stream_function = flaky
    return calls


async def test_a_long_build_waits_as_often_as_it_needs_while_it_gets_somewhere(api, builder_on):
    builder_on.setattr(runner, "BUSY_RETRIES", 2)
    model, _ = scripted([("look", {})] * 5 + [("change", {"summary": "tasks", "changes": [TASKS]})])
    busy(model, 2)  # a wait after every step: six waits, far more than two in a row
    use(builder_on, model)
    session = await runner.send(
        api.platform, await new_session(api), "a todo app", "auto", background=False
    )
    assert session.status == "idle", session.error
    assert sum(e["text"].startswith("Waiting") for e in session.events if e["type"] == "step") > 2
    assert [c["name"] for c in session.changes] == ["tasks"]


async def test_a_new_message_after_a_failed_run_is_answered(api, builder_on):
    builder_on.setattr(runner, "BUSY_RETRIES", 0)
    model, _ = scripted([("change", {"summary": "A task list", "changes": [TASKS]})])
    use(builder_on, model)
    session = await runner.send(
        api.platform, await new_session(api), "a todo app", "ask", background=False
    )
    assert session.status == "waiting"
    busy(model, 1)  # approving it runs into the limit and the run gives up
    yes = {p["id"]: True for p in session.pending}
    failed = await runner.decide(api.platform, session, yes, background=False)
    assert failed.status == "failed" and failed.pending == []
    model, _ = scripted([])
    use(builder_on, model)
    again = await runner.send(api.platform, failed, "carry on", "auto", background=False)
    assert again.status == "idle", again.error


async def test_the_plan_decides_whether_and_how_much_the_builder_answers(api, builder_on):
    """Free plans (0) don't get the builder, paid plans get messages a month, and a project without the limit has no limit."""
    async def answered(platform, row, message, mode, **_):
        return row

    builder_on.setattr(runner, "send", answered)
    overview = await api.studio.get(f"{ENV}/builder")
    assert overview["plan"]["allowed"] is None and overview["plan"]["included"] is True

    # Limits that don't name the builder at all (synced before it existed) do not include it either.
    await plan(api, max_active_connections=1000)
    assert (await api.studio.get(f"{ENV}/builder"))["plan"]["included"] is False

    await plan(api, builder_messages_per_month=0)
    assert (await api.studio.get(f"{ENV}/builder"))["plan"]["included"] is False
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{ENV}/builder/sessions", json={"message": "hi"})
    assert refused.value.status == 403 and "builder_not_included" in str(refused.value.body)
    assert await BuilderSession.filter(env="development").count() == 0

    await plan(api, builder_messages_per_month=2)
    session = await api.studio.post(f"{ENV}/builder/sessions", json={"message": "hi"})
    await api.studio.post(f"{ENV}/builder/sessions/{session['id']}/messages", json={"message": "and more"})
    with pytest.raises(ServiceError) as used_up:
        await api.studio.post(f"{ENV}/builder/sessions/{session['id']}/messages", json={"message": "again"})
    assert used_up.value.status == 403 and "quota_exceeded" in str(used_up.value.body)
    shown = (await api.studio.get(f"{ENV}/builder"))["plan"]
    assert (shown["allowed"], shown["used"], shown["left"], shown["extra"]["on"]) == (2, 2, 0, False)

    # Extra messages, paid from the balance: Cloud sets how many; each one is counted apart, then they run out too.
    await plan(api, builder_messages_per_month=2, builder_extra_per_month=1)
    await api.studio.post(f"{ENV}/builder/sessions/{session['id']}/messages", json={"message": "one more, paid"})
    extra = (await api.studio.get(f"{ENV}/builder"))["plan"]["extra"]
    assert extra == {"on": True, "allowed": 1, "used": 1, "left": 0}
    with pytest.raises(ServiceError) as no_more:
        await api.studio.post(f"{ENV}/builder/sessions/{session['id']}/messages", json={"message": "and another"})
    assert no_more.value.status == 403

    # A message the builder refuses (busy) is given back.
    await plan(api, builder_messages_per_month=3, builder_extra_per_month=1)

    async def busy(platform, row, message, mode, **_):
        raise runner.BuilderError(409, "It's still working on the last message.")

    builder_on.setattr(runner, "send", busy)
    with pytest.raises(ServiceError):
        await api.studio.post(f"{ENV}/builder/sessions/{session['id']}/messages", json={"message": "wait"})
    assert (await api.studio.get(f"{ENV}/builder"))["plan"]["used"] == 2


async def test_a_failed_run_gives_its_message_back_and_an_answered_one_keeps_it(api, builder_on):
    from pawabase_server.projects import quotas

    await plan(api, builder_messages_per_month=3)
    state = await api.platform.state("development")
    builder_on.setattr(runner, "BUSY_RETRIES", 0)

    # Counted as the route counts it, then the AI refuses every request: the run fails and the message comes back.
    model, _ = scripted([("look", {})])
    busy(model, 1)
    use(builder_on, model)
    row = await new_session(api)
    row.charged = await quotas.use_builder_message(state)
    await row.save()
    failed = await runner.send(api.platform, row, "a todo app", "auto", background=False)
    assert failed.status == "failed" and failed.charged is None
    assert (await api.studio.get(f"{ENV}/builder"))["plan"]["used"] == 0

    # Answered: the message stays spent.
    model, _ = scripted([])
    use(builder_on, model)
    row = await new_session(api)
    row.charged = await quotas.use_builder_message(state)
    await row.save()
    answered = await runner.send(api.platform, row, "hello", "auto", background=False)
    assert answered.status == "idle" and answered.charged is None
    assert (await api.studio.get(f"{ENV}/builder"))["plan"]["used"] == 1


async def test_it_reads_logs_errors_and_rows_and_writes_a_row_in_auto_mode(api, builder_on):
    model, _ = scripted(
        [
            ("change", {"summary": "tasks", "changes": [TASKS]}),
            ("write_rows", {"table": "tasks", "action": "create", "data": {"title": "Buy milk"}}),
            ("rows", {"table": "tasks", "filters": {"title": "eq.Buy milk"}}),
            ("logs", {"query": "level:error", "minutes": 30}),
            ("errors", {"days": 1}),
            ("requests", {"service": "data"}),
        ]
    )
    use(builder_on, model)
    session = await runner.send(api.platform, await new_session(api, "auto"), "a todo app with one task", "auto", background=False)
    assert session.status == "idle", session.error
    answers = {
        p.tool_name: str(p.content)
        for m in runner._load(session.messages)
        for p in getattr(m, "parts", [])
        if isinstance(p, ToolReturnPart)
    }
    assert "Buy milk" in answers["write_rows"] and "Buy milk" in answers["rows"]
    assert not any(text.startswith("FAILED") for text in answers.values()), answers
    steps = [e["text"] for e in session.events if e["type"] == "step"]
    assert any(s.startswith("Reading the logs") for s in steps) and any(s.startswith("Reading rows of tasks") for s in steps)


async def test_in_ask_mode_an_action_waits_for_a_yes_and_plan_mode_cannot_act(api, builder_on):
    model, seen = scripted([("publish_event", {"name": "order.placed", "payload": {"id": 1}})])
    use(builder_on, model)
    session = await runner.send(api.platform, await new_session(api), "fire a test order event", "ask", background=False)
    assert session.status == "waiting"
    assert session.pending[0]["summary"] == "Publish the event order.placed" and session.pending[0]["changes"] == []

    model, seen = scripted([])
    use(builder_on, model)
    await runner.send(api.platform, await new_session(api, "plan"), "what is failing?", "plan", background=False)
    offered = set(seen[0])
    assert {"logs", "errors", "rows", "query", "trace"} <= offered
    assert not offered & {"write_rows", "run_flow", "publish_event", "change"}


# ── the project's apps ─────────────────────────────────────────────────────

from tests.platform.test_agents import mcp_server  # noqa: E402,F401 - the real MCP server fixture agents' tests use


async def connect(api, name, url):
    await api.studio.post(f"{ENV}/connections", json={"name": name, "kind": "mcp", "config": {"url": url}})


async def test_pawa_uses_the_projects_apps_and_says_so(api, builder_on, mcp_server):
    url, called = mcp_server
    await connect(api, "tracker", url)
    model, seen = scripted([("tracker_find_issue", {"q": "login"})])
    use(builder_on, model)
    session = await runner.send(api.platform, await new_session(api), "find the login issue", "auto", background=False)
    assert session.status == "idle", session.error
    assert called == ["find_issue"]
    assert {"tracker_find_issue", "tracker_close_issue"} <= set(seen[0])
    assert any(e["type"] == "step" and e["text"] == "Using tracker find issue" for e in session.events)


async def test_in_ask_mode_an_app_that_writes_waits_for_a_yes(api, builder_on, mcp_server):
    url, called = mcp_server
    await connect(api, "tracker", url)
    model, _ = scripted([("tracker_find_issue", {"q": "login"}), ("tracker_close_issue", {"id": "7"})])
    use(builder_on, model)
    session = await runner.send(api.platform, await new_session(api), "close the login issue", "ask", background=False)
    # reading went ahead; closing waits
    assert called == ["find_issue"] and session.status == "waiting"
    [batch] = session.pending
    assert "Use tracker close issue" in json.dumps(batch)
    done = await runner.decide(api.platform, session, {batch["id"]: True}, background=False)
    assert done.status == "idle" and called == ["find_issue", "close_issue"]


async def test_plan_mode_only_gets_the_apps_tools_that_read(api, builder_on, mcp_server):
    url, _ = mcp_server
    await connect(api, "tracker", url)
    model, seen = scripted([])
    use(builder_on, model)
    await runner.send(api.platform, await new_session(api, mode="plan"), "what is open?", "plan", background=False)
    assert "tracker_find_issue" in seen[0] and "tracker_close_issue" not in seen[0]


async def test_an_app_that_cannot_be_reached_is_left_out_and_named(api, builder_on):
    await connect(api, "gone", "http://127.0.0.1:9/mcp")
    model, seen = scripted([])
    use(builder_on, model)
    session = await runner.send(api.platform, await new_session(api), "hello", "auto", background=False)
    assert session.status == "idle", session.error
    assert not any(name.startswith("gone_") for name in seen[0])
