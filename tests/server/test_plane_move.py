"""`pawabase-server plane`: the pure parts of a move (addresses, .env rewrites, names). The moves themselves need two Postgres servers
and two S3 servers; they were run end to end by hand (see deploy/README.md, "Moving a plane's data")."""

from __future__ import annotations

import json

from pawabase_server.plane import rewire
from pawabase_server.plane.database import Move, _statements
from pawabase_server.plane.pg import Address, slot_for, swap_host
from pawabase_server.plane.storage import _same

OLD = "postgres://pawabase_admin:s%40cret@10.0.0.10:5432/postgres?ssl=true"


def test_address_parts_and_shown_hide_the_password() -> None:
    a = Address(OLD)
    assert (a.host, a.port, a.database, a.user, a.password) == (
        "10.0.0.10",
        5432,
        "postgres",
        "pawabase_admin",
        "s@cret",
    )
    assert "cret" not in a.shown()
    assert a.at("core").database == "core"
    assert a.at("core").password == "s@cret"


def test_libpq_and_conninfo_translate_ssl() -> None:
    a = Address(OLD)
    assert "sslmode=require" in a.libpq() and "ssl=true" not in a.libpq()
    info = Address("postgres://u:it's@h:6000/db?sslmode=verify-full").conninfo()
    assert "host='h'" in info and "port='6000'" in info and "dbname='db'" in info
    assert "password='it\\'s'" in info and "sslmode='verify-full'" in info


def test_swap_host_changes_only_the_old_host_and_mapped_ports() -> None:
    assert (
        swap_host("postgres://u:p@old:6432/core", "old", "new", {6432: 7432})
        == "postgres://u:p@new:7432/core"
    )
    assert swap_host("postgres://u:p@old:5432/core", "old", "new", {6432: 7432}) == (
        "postgres://u:p@new:5432/core"
    )
    assert swap_host("redis://old:6379/0", "elsewhere", "new") == "redis://old:6379/0"
    assert swap_host("postgres://u:p@old/core", "old", "::1") == "postgres://u:p@[::1]/core"


def test_slot_names_are_safe_and_short() -> None:
    assert slot_for("Shop-App") == "pb_move_shop_app"
    assert len(slot_for("x" * 100)) == 63


def test_database_env_rewrites_database_addresses_only() -> None:
    templates = json.dumps({"default": "postgres://{role}:{password}@old:6432/{database}"})
    text = "\n".join(
        [
            "# a comment",
            "PAWABASE_DATABASE_URL=postgres://a:b@old:6432/core",
            'PAWABASE_DEFAULT_DATA_URL="postgres://a:b@old:6432/shared"',
            "PAWABASE_SHOP_DATA_URL=postgres://a:b@old:6432/shop",
            "PAWABASE_REDIS_URL=redis://old:6379/0",
            "PAWABASE_STORAGE_ENDPOINT=http://old:9000",
            f"PAWABASE_AGENT_DATABASES='{templates}'",
        ]
    )
    out, changed = rewire.database_env(text, "old", "new", {6432: 7432})
    assert set(changed) == {
        "PAWABASE_DATABASE_URL",
        "PAWABASE_DEFAULT_DATA_URL",
        "PAWABASE_SHOP_DATA_URL",
        "PAWABASE_AGENT_DATABASES",
    }
    values = rewire.read(out)
    assert values["PAWABASE_DATABASE_URL"] == "postgres://a:b@new:7432/core"
    assert 'PAWABASE_DEFAULT_DATA_URL="postgres://a:b@new:7432/shared"' in out  # quotes kept
    assert values["PAWABASE_REDIS_URL"] == "redis://old:6379/0"
    assert values["PAWABASE_STORAGE_ENDPOINT"] == "http://old:9000"
    assert json.loads(values["PAWABASE_AGENT_DATABASES"]) == {
        "default": "postgres://{role}:{password}@new:7432/{database}"
    }
    assert out.startswith("# a comment\n")
    # a second pass changes nothing
    assert rewire.database_env(out, "old", "new", {6432: 7432})[1] == []


def test_storage_env_sets_the_agent_keys_only_where_present() -> None:
    text = "PAWABASE_STORAGE_ENDPOINT=http://old:9000\nPAWABASE_STORAGE_ACCESS_KEY=a\n"
    out, changed = rewire.storage_env(
        text, {"endpoint": "http://new:9000", "access_key": "b", "secret_key": "c", "region": ""}
    )
    values = rewire.read(out)
    assert values["PAWABASE_STORAGE_ENDPOINT"] == "http://new:9000"
    assert values["PAWABASE_STORAGE_SECRET_KEY"] == "c"
    assert "PAWABASE_AGENT_S3_ENDPOINT" not in values
    assert "PAWABASE_STORAGE_REGION" not in values
    assert "PAWABASE_STORAGE_ENDPOINT" in changed

    with_agent = text + "PAWABASE_AGENT_S3_ENDPOINT=http://old:9000\n"
    values = rewire.read(rewire.storage_env(with_agent, {"endpoint": "http://new:9000"})[0])
    assert values["PAWABASE_AGENT_S3_ENDPOINT"] == "http://new:9000"


def test_statements_skip_comments_and_settings() -> None:
    sql = "-- dump\nSET statement_timeout = 0;\nCREATE ROLE a;\nALTER ROLE a WITH LOGIN;\n\\connect x\n"
    assert _statements(sql) == ["CREATE ROLE a;", "ALTER ROLE a WITH LOGIN;"]


def test_objects_compare_by_size_and_checksum() -> None:
    a = {"size": 3, "etag": "abc"}
    assert _same(a, {"size": 3, "etag": "abc"})
    assert not _same(a, {"size": 3, "etag": "abd"})
    assert not _same(a, None)
    assert _same({"size": 9, "etag": "x-2"}, {"size": 9, "etag": "y"})  # multipart: size only


def test_move_names_renamed_databases() -> None:
    move = Move(
        source=Address(OLD),
        target=Address(OLD.replace("10.0.0.10", "10.0.0.20")),
        databases=["shared"],
        rename={"shared": "shop"},
    )
    assert move.target_name("shared") == "shop"
    assert move.target_name("other") == "other"
