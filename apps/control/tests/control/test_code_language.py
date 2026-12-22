"""The .pwa language: short forms, conditions, round-trips, completion."""

import pytest

from control.control.code import project, syntax
from control.control.code.assist import complete
from control.control.definitions.blocks import validate_flow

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
    return next(item for item in syntax.parse(source, blocks()) if item.kind == "flow").data["definition"]


def steps(definition):
    return {node["id"]: (node["data"]["block"], node["data"]["config"]) for node in definition["nodes"]}


def edges(definition):
    return {(e["source"], e.get("sourceHandle", "next"), e["target"]) for e in definition["edges"]}


def round_trips(source):
    for item in syntax.parse(source, blocks()):
        text = syntax.print_declaration(item.kind, dict(item.data), blocks())
        again = syntax.parse(text, blocks())[0]
        if item.kind == "flow":
            assert syntax._shape(again.data["definition"]) == syntax._shape(item.data["definition"]), text
        else:
            assert again.data == item.data, text
    return True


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
    assert found["emit"][1] == {"event": "order.paid", "payload": {"order_id": "{{ steps.order.output.id }}"}}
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
    short = flow_of("flow f {\n    on request\n    order = orders.get(input.params.id)\n    return 200 order\n}\n")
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
            {"all": [{"any": [{"eq": ["$record.a", 1]}, {"eq": ["$record.b", 2]}]}, {"gte": ["$record.c", 3]}]},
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
        ("flow f {\n on request\n x = orders.get(input.id)\n if x.total - 1 > 0 { }\n}", "can't do arithmetic"),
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
    assert "total" in suggestions("    o = orders.get(input.id)\n    if o.", "\nflow broken {\n    ???\n")
