"""Moving a project from SQLite files to Postgres (tablo.database.move)."""

import json
import sqlite3
import uuid

import asyncpg
import pytest
from gatekit.move import Files, Unfit
from tablo.database import move

from tests.conftest import ADMIN_URL, postgres_only

FIELDS = [{"name": "title", "type": "string", "unique": True, "max_length": 5}, {"name": "n", "type": "integer", "indexed": True}, {"name": "doc", "type": "json"}, {"name": "later", "type": "string"}]


@pytest.fixture
def folder(tmp_path):
    meta, public = sqlite3.connect(tmp_path / "meta.db"), sqlite3.connect(tmp_path / "public.db")
    meta.execute('CREATE TABLE pb_resources (name TEXT, "table" TEXT, primary_key TEXT, id_type TEXT, fields TEXT, timestamps INT, owner_field TEXT, relations TEXT, indexes TEXT)')
    meta.execute("INSERT INTO pb_resources VALUES ('notes', 'notes', 'id', 'uuid', ?, 1, NULL, NULL, NULL)", (json.dumps(FIELDS),))
    public.executescript("""
        CREATE TABLE notes (id TEXT PRIMARY KEY, title TEXT UNIQUE, n INTEGER, doc TEXT, created_at TEXT, updated_at TEXT, extra TEXT);
        CREATE TABLE people (id INTEGER PRIMARY KEY, code VARCHAR(3) UNIQUE, born DATE, odd INTEGER, flag BOOLEAN DEFAULT 1);
        CREATE TABLE pets (id INTEGER PRIMARY KEY, person INTEGER REFERENCES people(id) ON DELETE CASCADE, name TEXT NOT NULL);
        CREATE INDEX people_born ON people(born);
        CREATE VIEW everyone AS SELECT * FROM people;
        INSERT INTO people VALUES (4, 'a', '2000-02-29', 1, 0), (9, 'long code', NULL, 'one', 1);
        INSERT INTO pets VALUES (1, 4, 'Rex, "the" dog'), (2, 9, '');
    """)
    for n in range(3):
        public.execute("INSERT INTO notes VALUES (?, ?, ?, ?, '2026-10-01T10:00:00+00:00', NULL, ?)", (str(uuid.uuid4()), f"title {n}", 10**n, '{"a": [1, null, "é"]}', "kept" if n else None))
    meta.commit(), public.commit(), meta.close(), public.close()
    return tmp_path


def change(folder, sql):
    connection = sqlite3.connect(folder / "public.db")
    connection.execute(sql)
    connection.commit(), connection.close()


@pytest.fixture
async def postgres():
    if not ADMIN_URL:
        pytest.skip("needs a Postgres")
    name, admin = f"move_{uuid.uuid4().hex[:10]}", await asyncpg.connect(ADMIN_URL)
    await admin.execute(f'CREATE DATABASE "{name}"')
    yield ADMIN_URL.rsplit("/", 1)[0] + f"/{name}"
    await admin.execute(f'DROP DATABASE "{name}" WITH (FORCE)')
    await admin.close()


def test_check_finds_nothing_wrong_and_says_what_stays(folder):
    report = move.check(Files(folder))
    assert report["ok"] and report["rows"] == 8 and len(report["left"]) == 1 and "everyone" in report["left"][0]


def test_check_names_the_row_postgres_would_refuse(folder):
    change(folder, "UPDATE notes SET n = 'many' WHERE n = 1")
    report = move.check(Files(folder))
    assert not report["ok"] and [(p["table"], p["column"]) for p in report["problems"]] == [("notes", "n")]
    assert "'many' is not a whole number" in report["problems"][0]["problem"]


@postgres_only
async def test_the_whole_project_arrives(folder, postgres):
    report = await move.copy(Files(folder), postgres, postgres, say=lambda message: None)
    assert report["rows"] == 7 and report["left"][0] == "meta.pb_resources: 1 rows of an older version"
    there = await asyncpg.connect(postgres)
    try:
        assert await there.fetchval("SELECT count(*) FROM notes WHERE doc = '{\"a\": [1, null, \"é\"]}'::jsonb") == 3
        assert await there.fetchval("SELECT count(*) FROM notes WHERE extra = 'kept'") == 2  # a column the definition does not have keeps its name
        columns = {row["column_name"] for row in await there.fetch("SELECT column_name FROM information_schema.columns WHERE table_name = 'notes'")}
        assert "later" not in columns  # defined, never applied: still not
        assert [tuple(r) for r in await there.fetch("SELECT code, odd, flag FROM people ORDER BY id")] == [("a", "1", False), ("long code", "one", True)]
        assert await there.fetchval("INSERT INTO people (code) VALUES ('new') RETURNING id") == 10
        await there.execute("DELETE FROM people WHERE id = 4")
        assert await there.fetchval("SELECT count(*) FROM pets") == 1  # the link came along
        assert await there.fetchval("SELECT count(*) FROM pg_indexes WHERE indexname IN ('people_born', 'ix_notes_n')") == 2
        assert await there.fetchval("SELECT relname FROM pg_class WHERE relname = 'everyone'") is None
    finally:
        await there.close()


@postgres_only
async def test_a_value_that_does_not_fit_stops_it(folder, postgres):
    change(folder, "UPDATE notes SET created_at = 'soon' WHERE n = 1")
    with pytest.raises(Unfit, match="notes, column created_at: 'soon' is not a date and time"):
        await move.copy(Files(folder), postgres, postgres, say=lambda message: None)
