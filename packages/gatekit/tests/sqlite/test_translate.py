import pytest
from gatekit.sqlite.address import Address, is_sqlite
from gatekit.sqlite.translate import translate


@pytest.mark.parametrize(
    ("given", "want"),
    [
        ("SELECT $1, $2, $1", "SELECT ?1, ?2, ?1"),
        ("VALUES ($1::jsonb, $2::float8)", "VALUES (?1, ?2)"),
        ("SELECT id FROM q LIMIT 1 FOR UPDATE OF q SKIP LOCKED", "SELECT id FROM q LIMIT 1 "),
        ("SELECT * FROM public.orders", "SELECT * FROM main.orders"),
        ('SELECT "public"."orders"."id" FROM "public"."orders"', 'SELECT "main"."orders"."id" FROM "main"."orders"' .replace('"main"', "main")),
        ("SELECT * FROM meta.pb_policies", "SELECT * FROM meta.pb_policies"),
        ("SELECT '$1 public.x ::text', 'it''s $2'", "SELECT '$1 public.x ::text', 'it''s $2'"),
        ('SELECT "a$1" -- public.orders $1', 'SELECT "a$1" -- public.orders $1'),
        ("SELECT o.public FROM orders o", "SELECT o.public FROM orders o"),
    ],
)
def test_only_the_spellings_that_differ_change(given, want):
    assert translate(given, "public") == want


def test_an_address_names_a_folder_and_a_schema():
    address = Address.parse("sqlite:///data/sqlite?schema=idhub")
    assert str(address.file) == "/data/sqlite/idhub.db"
    assert Address.parse("sqlite:///data/sqlite", schema="storage").schema == "storage"
    assert address.url("meta") == "sqlite:///data/sqlite?schema=meta"
    assert not is_sqlite("postgres://x") and not is_sqlite("") and not is_sqlite(None)


def test_a_schema_that_does_not_exist_is_refused():
    with pytest.raises(ValueError, match="no schema"):
        Address.parse("sqlite:///data?schema=../../etc/passwd")
