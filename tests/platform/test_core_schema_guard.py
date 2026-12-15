"""The installation's own tables must never be hidden by a schema of another name in the same database (seen 2026-12-13)."""

from pawabase_server.db.database import pinned_to_public
from pawabase_server.db.tenancy import same_database


def test_same_database_ignores_role_options_and_case():
    assert same_database("postgres://a:b@postgres:5432/pawabase", "postgres://pawabase:x@POSTGRES/pawabase?ssl=1")


def test_different_database_or_host_is_not_the_same():
    assert not same_database("postgres://a@h/db1", "postgres://a@h/db2")
    assert not same_database("postgres://a@h1/db", "postgres://a@h2/db")
    assert not same_database("postgres://a@h:5433/db", "postgres://a@h:5432/db")


def test_sqlite_is_never_reported_as_the_same_postgres_database():
    assert not same_database("sqlite:///x.db", "sqlite:///x.db")


def test_core_url_gets_public_unless_it_already_chooses_a_schema():
    assert pinned_to_public("postgres://u:p@h:5432/db?minsize=1").endswith("minsize=1&schema=public")
    assert pinned_to_public("postgres://u:p@h/db?schema=custom") == "postgres://u:p@h/db?schema=custom"
    assert pinned_to_public("sqlite:///x.db") == "sqlite:///x.db"
