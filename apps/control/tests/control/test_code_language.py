"""The .pwa language: short forms, conditions, round-trips, completion."""

import pytest

from control.control.code import syntax
from control.control.code.assist import complete

TABLES = """
resource orders {
    fields {
        total   integer  required
        status  string   required  default="pending"  enum=["pending", "paid"]
    }
}
"""

def round_trips(source):
    for item in syntax.parse(source):
        text = syntax.print_declaration(item.kind, dict(item.data))
        again = syntax.parse(text)[0]
        assert again.data == item.data, text
    return True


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
    item = syntax.parse(f"policy p {{\n    condition: {written}\n}}\n")[0]
    assert item.data["condition"] == meaning
    assert round_trips(f"policy p {{\n    condition: {written}\n}}\n")
    assert "$" not in syntax.print_declaration("policy", dict(item.data))


def test_condition_objects_are_still_accepted():
    item = syntax.parse('policy p {\n    condition: { eq: ["$record.a", 1] }\n}\n')[0]
    assert item.data["condition"] == {"eq": ["$record.a", 1]}


@pytest.mark.parametrize(
    "source",
    [
        TABLES,
        'mail_template welcome {\n    subject: "Hi {{ name }}"\n    html: """\n<p>\n  Hello\n</p>"""\n}\n',
    ],
)
def test_what_is_written_reads_back(source):
    assert round_trips(source)


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("policy p {\n condition: record.a = 1\n}", "compare with `==`"),
        ("policy p {\n condition: record.a - 1 > 0\n}", "can't do arithmetic"),
        ('flow pay {\n on request\n}', "isn't part of Pawabase any more"),
        ("fn helper() { }", "expected a declaration"),
        ("policy p {\n condition: record.a ==\n}", "expected a value"),
        ('resource r {\n name: "x"\n name: "y"\n}', "written twice"),
    ],
)
def test_mistakes_say_what_is_wrong(source, message):
    with pytest.raises(syntax.PwaError) as caught:
        syntax.parse(source)
    assert message in caught.value.message
    assert caught.value.line >= 1


@pytest.mark.parametrize(
    "source",
    [
        "policy p { condition: " + "[" * 50_000 + " }",
        "policy p { condition: " + "(" * 50_000 + " }",
        "policy p { condition: " + "not " * 50_000 + "a }",
    ],
)
def test_hostile_nesting_is_refused_not_fatal(source):
    with pytest.raises(syntax.PwaError) as caught:
        syntax.parse(source)
    assert "nested too deeply" in caught.value.message


def suggestions(text):
    files = {"t.pwa": TABLES, "a.pwa": text + "\n}\n"}
    found = complete(files, "a.pwa", text.count("\n") + 1, len(text.split("\n")[-1]))
    return [item["label"] for item in found["items"]]


def test_completion_knows_declarations_columns_and_rules():
    assert {"resource", "policy", "bucket"} <= set(suggestions("")) and "flow" not in suggestions("")
    assert {"authenticated", "role", "owner"} <= set(suggestions("policy p {\n    condition: "))
    assert {"total", "status"} <= set(suggestions("policy p {\n    condition: record."))
    assert "read_policy" in suggestions("bucket b {\n    ")
