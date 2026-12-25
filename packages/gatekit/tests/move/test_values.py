"""What a value in a SQLite file is in Postgres, and that both sides' text for one value compares equal."""

import pytest
from gatekit.move import Unfit
from gatekit.move.values import as_text, canonical, without_nul


@pytest.mark.parametrize(
    ("value", "kind", "text"),
    [
        (None, "bigint", None),
        (3.0, "integer", "3"),
        (1, "boolean", "true"),
        ("2026-12-05T10:00:00+02:00", "timestamp with time zone", "2026-12-05T08:00:00+00:00"),
        ("2026-12-05 08:00:00", "TIMESTAMPTZ", "2026-12-05T08:00:00+00:00"),
        ("2026-12-05 08:00:00Z", "timestamp with time zone", "2026-12-05T08:00:00+00:00"),
        ("0B9E3C1E11114222833312345678" + "90AB", "uuid", "0b9e3c1e-1111-4222-8333-1234567890ab"),
        (b"\x00\xff", "bytea", "\\x00ff"),
        ([1, None, 3], "integer[]", "{1,0,3}"),
        ("é, \"x\"\n", "character varying(3)", "é, \"x\"\n"),
    ],
)
def test_a_value_as_postgres_reads_it(value, kind, text):
    assert as_text(value, kind) == text


@pytest.mark.parametrize(
    ("value", "kind"),
    [("three", "bigint"), (2**31, "integer"), (1.5, "integer"), ("yes", "boolean"), ("soon", "timestamp with time zone"), ("x", "uuid"), ("{", "jsonb"), ('"\\u0000"', "jsonb"), ("a\x00", "text")],
)
def test_a_value_postgres_would_refuse(value, kind):
    with pytest.raises(Unfit):
        as_text(value, kind)


@pytest.mark.parametrize(
    ("sent", "answered", "kind"),
    [
        ("2026-12-05T08:00:00.100000+00:00", "2026-12-05 08:00:00.1+00", "timestamp with time zone"),
        ('{"b": 1.50, "a": [1, 12345678901234567890]}', '{"a": [1, 12345678901234567890], "b": 1.5}', "jsonb"),
        ("true", "t", "boolean"),
        ("1.10", "1.1", "numeric"),
        ("0.1", "0.1", "real"),
        ("ab", "ab   ", "character(5)"),
    ],
)
def test_both_sides_compare_equal(sent, answered, kind):
    assert canonical(sent, kind) == canonical(answered, kind)


def test_different_values_do_not():
    assert canonical('{"a": 1}', "jsonb") != canonical('{"a": true}', "jsonb")
    assert canonical("9007199254740993", "bigint") != canonical("9007199254740992", "bigint")


def test_a_log_line_loses_its_nul_characters():
    assert without_nul("a\x00b\\u0000") == "ab" and without_nul(5) == 5
