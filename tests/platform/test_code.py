"""Pawabase as code (``.pwa``): reading and writing the language, completion, and plan / deploy."""

import pytest

from pawabase_server.core.clients import ServiceError
from pawabase_server.edge import scopes
from pawabase_server.flows import validate_flow
from pawabase_server.pwa import project, syntax
from pawabase_server.pwa.assist import complete

ENV = "/platform/v1/envs/development"
CODE = f"{ENV}/code"

TABLES = """
resource orders {
    fields {
        total   integer  required
        status  string   required  default="pending"  enum=["pending", "paid"]
    }
}
"""

FLOWS = """
route POST "/orders/{id}/pay" {
    handler: "pay"
    policy: "public"
}

# Take a pending order and mark it paid.
flow pay {
    on request
    order = orders.get(input.params.id) else fail 404 "No such order"
    if order.status == "pending" and order.total > 0 {
        paid = orders.update(order.id, { status: "paid" })
        emit "order.paid" { order_id: order.id }
        return 200 paid
    } else {
        fail 409 "Already paid"
    }
}
"""


def blocks():
    return project.blocks()


def flow_of(source):
    return next(item for item in syntax.parse(source, blocks()) if item.kind == "flow").data[
        "definition"
    ]


def steps(definition):
    return {
        node["id"]: (node["data"]["block"], node["data"]["config"]) for node in definition["nodes"]
    }


def edges(definition):
    return {(e["source"], e.get("sourceHandle", "next"), e["target"]) for e in definition["edges"]}


def round_trips(source):
    """Print what was read, read it again: the same thing."""
    for item in syntax.parse(source, blocks()):
        text = syntax.print_declaration(item.kind, dict(item.data), blocks())
        again = syntax.parse(text, blocks())[0]
        if item.kind == "flow":
            assert syntax._shape(again.data["definition"]) == syntax._shape(
                item.data["definition"]
            ), text
        else:
            assert again.data == item.data, text
    return True


# ── the language ────────────────────────────────────────────────────────


def test_short_forms_are_the_blocks_they_stand_for():
    definition = flow_of(FLOWS)
    assert validate_flow(definition) == []
    found = steps(definition)
    assert found["in"] == ("trigger.http", {})
    assert found["order"] == ("resource.get", {"resource": "orders", "id": "{{ input.params.id }}"})
    assert found["fail"] == ("error.raise", {"status": 404, "message": "No such order"})
    assert found["if"][1]["condition"] == {
        "all": [
            {"eq": ["$steps.order.output.status", "pending"]},
            {"gt": ["$steps.order.output.total", 0]},
        ]
    }
    assert found["paid"] == (
        "resource.update",
        {"resource": "orders", "id": "{{ steps.order.output.id }}", "data": {"status": "paid"}},
    )
    assert found["emit"][1] == {
        "event": "order.paid",
        "payload": {"order_id": "{{ steps.order.output.id }}"},
    }
    assert ("order", "missing", "fail") in edges(definition)
    assert ("if", "true", "paid") in edges(definition)
    assert ("if", "false", "fail_2") in edges(definition)


@pytest.mark.parametrize(
    ("block", "output"),
    [
        ('orders.get("1")', "missing"),
        ('cache.get(key: "k")', "miss"),
        ("auth.user()", "anonymous"),
        ('policy.check(policy: "p")', "denied"),
        ('http.request(url: "https://example.com")', "failed"),
        ("control.noop()", "error"),
    ],
)
def test_else_is_each_blocks_other_way_out(block, output):
    definition = flow_of(f'flow f {{\n    on manual\n    x = {block} else fail 400 "no"\n}}\n')
    assert ("x", output, "fail") in edges(definition)
    assert round_trips(f'flow f {{\n    on manual\n    x = {block} else fail 400 "no"\n}}\n')


def test_long_and_short_forms_mean_the_same():
    short = flow_of(
        "flow f {\n    on request\n    order = orders.get(input.params.id)\n    return 200 order\n}\n"
    )
    long = flow_of(
        'flow f {\n    in = trigger.http()\n    order = resource.get(resource: "orders", id: "{{ input.params.id }}")\n'
        '    return = response.return(status: 200, body: "{{ steps.order.output }}")\n}\n'
    )
    assert syntax._shape(short) == syntax._shape(long)


@pytest.mark.parametrize(
    ("written", "meaning"),
    [
        ('role("staff")', {"role": "staff"}),
        ("authenticated", {"authenticated": True}),
        (
            'record.owner_id == auth.user_id or role("staff")',
            {"any": [{"eq": ["$record.owner_id", "$auth.user_id"]}, {"role": "staff"}]},
        ),
        ("not record.hidden", {"not": {"truthy": "$record.hidden"}}),
        ('record.kind in ["a", "b"]', {"in": ["$record.kind", ["a", "b"]]}),
        ('record.kind not in ["a"]', {"not_in": ["$record.kind", ["a"]]}),
        ("record.note is empty", {"empty": "$record.note"}),
        ("record.note is not empty", {"not": {"empty": "$record.note"}}),
        ("record.deleted_at exists", {"exists": "$record.deleted_at"}),
        ('record.title starts with "A"', {"starts_with": ["$record.title", "A"]}),
        (
            "(record.a == 1 or record.b == 2) and record.c >= 3",
            {
                "all": [
                    {"any": [{"eq": ["$record.a", 1]}, {"eq": ["$record.b", 2]}]},
                    {"gte": ["$record.c", 3]},
                ]
            },
        ),
    ],
)
def test_conditions_read_and_write_as_sentences(written, meaning):
    item = syntax.parse(f"policy p {{\n    condition: {written}\n}}\n", blocks())[0]
    assert item.data["condition"] == meaning
    assert round_trips(f"policy p {{\n    condition: {written}\n}}\n")
    assert "$" not in syntax.print_declaration("policy", dict(item.data), blocks())


def test_condition_objects_are_still_accepted():
    item = syntax.parse('policy p {\n    condition: { eq: ["$record.a", 1] }\n}\n', blocks())[0]
    assert item.data["condition"] == {"eq": ["$record.a", 1]}


@pytest.mark.parametrize(
    "source",
    [
        FLOWS,
        TABLES,
        'flow f {\n    on event "user.created"\n    set { name: input.event.payload.name }\n}\n',
        'flow f {\n    on schedule "0 1 * * *"\n    stale = orders.list(where: { status: "pending" }, sort: "-created_at", limit: 20)\n    each stale.data {\n        orders.delete(item.id)\n    }\n}\n',
        "flow f {\n    on manual\n    a = control.noop()\n    other = trigger.manual()\n    b = control.noop()\n    connect b -> a\n}\n",
        'flow f {\n    on request\n    call = http.request(url: "https://example.com", method: "GET") else fail 502 "down"\n    return 200 "Hello {{ input.body.name }}"\n}\n',
        'mail_template welcome {\n    subject: "Hi {{ name }}"\n    html: """\n<p>\n  Hello\n</p>"""\n}\n',
    ],
)
def test_what_is_written_reads_back(source):
    assert round_trips(source)


def test_comments_and_layout_are_not_part_of_the_meaning():
    a = flow_of("flow f {\n    on request\n    return 200\n}\n")
    b = flow_of("# why\nflow f {\n\n    on request   # start\n    return 200\n}\n")
    assert syntax._shape(a) == syntax._shape(b)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("flow f {\n on request\n if a.b == 1 { }\n}", "no step or value called `a`"),
        ("flow f {\n on request\n if input.a = 1 { }\n}", "compare with `==`"),
        (
            "flow f {\n on request\n x = orders.get(input.id)\n if x.total - 1 > 0 { }\n}",
            "can't do arithmetic",
        ),
        ("flow f {\n on request\n return 200\n return 200\n}", "nothing comes after `return`"),
        ("flow f {\n on request\n orders.find(1)\n}", "there is no step `orders.find`"),
        ("flow f {\n a = control.noop()\n a = control.noop()\n}", "two steps called `a`"),
        ("flow f {\n a = control.noop()\n connect a -> b\n}", "isn't one of its steps"),
        ("fn helper() { }", "expected a declaration"),
        ("policy p {\n condition: record.a ==\n}", "expected a value"),
        ('resource r {\n name: "x"\n name: "y"\n}', "written twice"),
    ],
)
def test_mistakes_say_what_is_wrong(source, message):
    with pytest.raises(syntax.PwaError) as caught:
        syntax.parse(source, blocks())
    assert message in caught.value.message
    assert caught.value.line >= 1


@pytest.mark.parametrize(
    "source",
    [
        "policy p { condition: " + "[" * 50_000 + " }",
        "policy p { condition: " + "(" * 50_000 + " }",
        "policy p { condition: " + "not " * 50_000 + "a }",
        "flow f {\n" + "if input.a { " * 5_000,
    ],
)
def test_hostile_nesting_is_refused_not_fatal(source):
    with pytest.raises(syntax.PwaError) as caught:
        syntax.parse(source, blocks())
    assert "nested too deeply" in caught.value.message


# ── completion ──────────────────────────────────────────────────────────


def suggestions(body, extra=""):
    text = "flow pay {\n    on request\n" + body
    line = text.count("\n") + 1
    files = {"t.pwa": TABLES + extra, "f.pwa": text + "\n}\n"}
    found = complete(files, "f.pwa", line, len(text.split("\n")[-1]))
    return [item["label"] for item in found["items"]]


def test_completion_knows_tables_steps_and_values():
    got = "    order = orders.get(input.params.id)\n"
    assert {"if", "return", "fail", "orders.get"} <= set(suggestions("    "))
    assert {"get", "list", "create", "update"} <= set(suggestions("    orders."))
    assert {"total", "status", "id"} <= set(suggestions(got + "    if order."))
    assert suggestions(got + "    if order.status == ")[:2] == ['"pending"', '"paid"']
    assert "==" in suggestions(got + "    if order.status ")
    assert suggestions("    orders.list(") == ["where", "sort", "limit", "offset"]
    assert suggestions("    orders.create({ ") == ["total", "status"]
    assert suggestions('    orders.create({ status: "') == ["paid", "pending"]
    assert suggestions("    on ")[:2] == ["request", "event"]


def test_completion_knows_what_the_route_accepts():
    route = '\nroute POST "/orders/{id}/pay" {\n    handler: "pay"\n    input_fields: [{ name: "note", type: "string" }]\n}\n'
    assert suggestions("    return input.body.", route) == ["note"]
    assert suggestions("    x = orders.get(input.params.", route) == ["id"]


def test_completion_survives_a_file_that_does_not_parse_yet():
    assert "total" in suggestions(
        "    o = orders.get(input.id)\n    if o.", "\nflow broken {\n    ???\n"
    )


# ── plan and deploy ─────────────────────────────────────────────────────


async def pull(api):
    return await api.studio.get(CODE)


async def plan(api, files):
    return await api.studio.post(f"{CODE}/plan", json={"files": files})


async def deploy(api, files, **extra):
    return await api.studio.post(f"{CODE}/deploy", json={"files": files, **extra})


def changed(report):
    return [(c["action"], c["kind"], c["key"]) for c in report["changes"]]


@pytest.fixture
async def deployed(api):
    files = {**(await pull(api))["files"], "shop.pwa": TABLES + FLOWS}
    result = await deploy(api, files)
    return api, result["files"]


async def test_plan_changes_nothing(api):
    report = await plan(api, {"shop.pwa": TABLES + FLOWS})
    assert report["ok"], report["errors"]
    assert {
        ("create", "resource", "orders"),
        ("create", "flow", "pay"),
        ("create", "route", "POST /orders/{id}/pay"),
    } <= set(changed(report))
    assert (await api.studio.get(f"{ENV}/flows"))["data"] == []


async def test_deploy_makes_the_environment_and_the_flow_runs(deployed):
    api, files = deployed
    assert (await plan(api, files))["changes"] == []
    headers = api.context_headers("development")
    order = await api.http.post("/rest/v1/orders/missing/pay", json={}, headers=headers)
    assert order.status_code == 404
    assert "No such order" in order.text


async def test_files_keep_their_text_and_dashboard_edits_reach_them(deployed):
    api, files = deployed
    assert "# Take a pending order and mark it paid." in files["shop.pwa"]
    assert (await pull(api))["files"] == files

    row = next(r for r in (await api.studio.get(f"{ENV}/routes"))["data"] if r["handler"] == "pay")
    body = {k: row[k] for k in ("method", "path", "handler")}
    await api.studio.put(f"{ENV}/routes/{row['id']}", json={**body, "policy": "authenticated"})

    after = (await pull(api))["files"]["shop.pwa"]
    assert 'policy: "authenticated"' in after
    assert "# Take a pending order and mark it paid." in after
    assert after.split("flow pay")[1] == files["shop.pwa"].split("flow pay")[1]


async def test_something_made_in_the_dashboard_appears_in_the_code(api):
    await api.studio.post(f"{ENV}/policies", json={"name": "staff", "condition": {"role": "staff"}})
    files = (await pull(api))["files"]
    assert 'condition: role("staff")' in files["access.pwa"]


async def test_a_stale_deploy_is_refused(deployed):
    api, files = deployed
    revision = (await pull(api))["revision"]
    await api.studio.post(f"{ENV}/policies", json={"name": "late", "condition": True})
    with pytest.raises(ServiceError) as caught:
        await deploy(api, files, revision=revision)
    assert caught.value.status == 409
    assert caught.value.body["code"] == "stale"


async def test_deleting_needs_saying_so_and_history_undoes_it(deployed):
    api, files = deployed
    without = {**files, "shop.pwa": files["shop.pwa"].split("route POST")[0]}
    report = await plan(api, without)
    assert all(c["destructive"] for c in report["changes"])
    with pytest.raises(ServiceError) as caught:
        await deploy(api, without)
    assert caught.value.body["code"] == "confirm_destructive"
    assert (await api.studio.get(f"{ENV}/flows"))["data"]

    await deploy(api, without, allow_destructive=True)
    assert (await api.studio.get(f"{ENV}/flows"))["data"] == []

    latest = (await api.studio.get(f"{CODE}/history"))["data"][0]
    assert ("delete", "flow", "pay") in [
        (c["action"], c["kind"], c["key"]) for c in latest["changes"]
    ]
    await api.studio.post(
        f"{CODE}/history/{latest['id']}/rollback", json={"allow_destructive": True}
    )
    assert [f["name"] for f in (await api.studio.get(f"{ENV}/flows"))["data"]] == ["pay"]


async def test_dropping_a_column_is_flagged(deployed):
    api, files = deployed
    narrower = {
        **files,
        "shop.pwa": files["shop.pwa"].replace("        total   integer  required\n", ""),
    }
    narrower["shop.pwa"] = narrower["shop.pwa"].replace(" and order.total > 0", "")
    change = next(c for c in (await plan(api, narrower))["changes"] if c["kind"] == "resource")
    assert change["destructive"] and "removes the column `total`" in change["loses"][0]


async def test_broken_files_change_nothing(api):
    files = {
        "a.pwa": "policy fine {\n    condition: true\n}\n",
        "b.pwa": "flow broken {\n    nope\n}\n",
    }
    report = await plan(api, files)
    assert not report["ok"] and report["errors"][0]["file"] == "b.pwa" and report["changes"] == []
    with pytest.raises(ServiceError) as caught:
        await deploy(api, files)
    assert caught.value.status == 422
    assert (await api.studio.get(f"{ENV}/policies"))["data"] == []


async def test_the_same_thing_twice_and_a_route_to_nowhere_are_errors(api):
    twice = await plan(
        api,
        {
            "a.pwa": "policy p {\n condition: true\n}\n",
            "b.pwa": "policy p {\n condition: false\n}\n",
        },
    )
    assert "already declared in a.pwa" in twice["errors"][0]["message"]
    nowhere = await plan(api, {"a.pwa": 'route GET "/x" {\n    handler: "ghost"\n}\n'})
    assert "isn't declared" in nowhere["errors"][0]["message"]


async def test_values_of_secrets_never_appear(api):
    await api.studio.put(
        f"{ENV}/secrets/PAY_KEY", json={"value": "sk_live_do_not_print_1234567890"}
    )
    await api.studio.post(
        f"{ENV}/webhooks", json={"name": "out", "url": "https://example.com/hook"}
    )
    text = "\n".join((await pull(api))["files"].values())
    assert "secret PAY_KEY" in text
    assert "sk_live" not in text and "whsec" not in text and "ciphertext" not in text


async def test_a_secret_declared_in_code_without_a_value_is_only_a_warning(api):
    report = await plan(api, {"a.pwa": "secret NEW_KEY {}\n"})
    assert report["ok"] and report["changes"] == []
    assert "has no value yet" in report["warnings"][0]["message"]


async def test_completion_over_the_api(deployed):
    api, files = deployed
    text = "flow x {\n    on request\n    orders.\n}\n"
    reply = await api.studio.post(
        f"{CODE}/assist", json={"files": {"x.pwa": text}, "file": "x.pwa", "line": 3, "ch": 11}
    )
    assert "list" in [item["label"] for item in reply["completions"]["items"]]


async def test_file_names_are_checked(api):
    with pytest.raises(ServiceError) as caught:
        await plan(api, {"../../etc/passwd": "policy p {\n condition: true\n}\n"})
    assert caught.value.status == 422


@pytest.mark.parametrize(
    "source",
    [
        'policy p {\n    condition: { neq: ["$record.a", 1] }\n}\n',
        'flow f {\n    on request\n    x = control.if(condition: { neq: ["$input.a", 1] })\n}\n',
        "flow empty {\n}\n",
    ],
)
async def test_what_would_only_fail_when_it_runs_is_caught_by_the_plan(api, source):
    report = await plan(api, {"a.pwa": source})
    assert not report["ok"], report
    assert report["errors"][0]["file"] == "a.pwa"


# ── who may ─────────────────────────────────────────────────────────────


def test_code_has_its_own_scope():
    assert scopes.allows(["code:read"], "GET", CODE)
    assert not scopes.allows(["code:read"], "POST", f"{CODE}/deploy")
    assert scopes.allows(["code:write"], "POST", f"{CODE}/deploy")
    for other in ("resources:*", "flowdefs:*", "webhooks:*", "secrets:*"):
        assert not scopes.allows([other], "POST", f"{CODE}/deploy"), other
    deploy_preset = next(p for p in scopes.PRESETS if p["id"] == "deploy")
    assert not scopes.allows(deploy_preset["scopes"], "POST", f"{CODE}/deploy")


async def test_a_very_large_declaration_gets_its_own_file_and_files_stay_moderate(api):
    big = "x" * (project.ALONE + 1)
    await api.studio.post(
        f"{ENV}/mail-templates", json={"name": "huge", "subject": "s", "html": big}
    )
    for i in range(12):
        await api.studio.post(
            f"{ENV}/mail-templates", json={"name": f"m{i}", "subject": "s", "html": "y" * 15_000}
        )
    files = (await pull(api))["files"]
    assert "mail_huge.pwa" in files
    assert all(len(text) <= project.FULL for name, text in files.items() if name != "mail_huge.pwa")
    assert {"mail.pwa", "mail_2.pwa"} <= set(files)
    assert (await plan(api, files))["changes"] == []


async def test_a_large_project_is_laid_out_by_feature(api):
    names = [f"{group}_{i}" for group in ("orders", "pages") for i in range(4)] + ["lonely"]
    for name in names:
        await api.studio.post(
            f"{ENV}/mail-templates", json={"name": name, "subject": "s", "html": "y" * 6_000}
        )
    files = (await pull(api))["files"]
    assert {"mail_orders.pwa", "mail_pages.pwa", "mail.pwa"} <= set(files)
    assert files["mail_orders.pwa"].count("mail_template ") == 4
    assert "lonely" in files["mail.pwa"]
    assert (await plan(api, files))["changes"] == []


async def test_a_small_project_keeps_one_file_for_each_kind(api):
    for i in range(4):
        await api.studio.post(
            f"{ENV}/mail-templates", json={"name": f"orders_{i}", "subject": "s", "html": "hi"}
        )
    assert [name for name in (await pull(api))["files"] if name.startswith("mail")] == ["mail.pwa"]
