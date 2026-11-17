"""SQL that changes the database's structure comes back with what it means and how to put it right."""

import pytest

from pawabase_server.core.clients import ServiceError
from pawabase_server.data.ddl import parse

ENV = "/platform/v1/envs/development"


def test_statements_are_read_for_the_tables_they_touch():
    assert parse('CREATE TABLE IF NOT EXISTS "main"."tickets" (id int)') == [
        {"action": "create_table", "table": "tickets"}
    ]
    assert parse("ALTER TABLE tickets RENAME TO cases") == [
        {"action": "rename_table", "table": "tickets", "to": "cases"}
    ]
    assert parse("-- note\nALTER TABLE `tickets` ADD COLUMN x TEXT; DROP TABLE tickets")[1] == {
        "action": "drop_table",
        "table": "tickets",
    }
    assert parse("SELECT * FROM tickets") == []
    assert parse("INSERT INTO tickets VALUES (1)") == []


async def sql(api, text):
    return await api.studio.post(f"{ENV}/database/query", json={"sql": text, "allow_write": True})


@pytest.fixture
async def tickets(api):
    await api.studio.post(
        f"{ENV}/resources",
        json={
            "name": "tickets",
            "fields": [{"name": "subject", "type": "string"}],
            "operations": {"list": {"enabled": True, "policy": "public"}},
        },
    )
    await api.studio.post(f"{ENV}/resources/tickets/schema/apply", json={})
    return api


@pytest.mark.parametrize(
    "statement",
    [
        'CREATE TABLE notes ("id" CHAR(26) PRIMARY KEY, "text" TEXT)',
        'ALTER TABLE "tickets" ADD COLUMN "assignee" TEXT',
        'ALTER TABLE "tickets" RENAME TO "cases"',
        'CREATE INDEX "by_subject" ON "tickets" ("subject")',
        'SELECT * INTO "copy" FROM "tickets"',
        'EXPLAIN ANALYZE CREATE TABLE "sneaky" AS SELECT 1',
    ],
)
async def test_the_sql_editor_never_creates_or_changes_a_table(tickets, statement):
    """Tables are made and changed in Tables, so the API, policies and history always know about them."""
    with pytest.raises(ServiceError) as refused:
        await sql(tickets, statement)
    assert refused.value.status == 403 and "Tables" in str(refused.value.body)
    overview = await tickets.studio.get(f"{ENV}/database")
    assert {t["name"] for t in overview["tables"]} & {"notes", "cases", "copy", "sneaky"} == set()


async def test_dropping_a_resources_table_says_what_it_breaks(tickets):
    dropped = await sql(tickets, 'DROP TABLE "tickets"')
    assert (
        dropped["warnings"][0]["level"] == "error"
        and "backup" in " ".join(dropped["warnings"][0]["steps"]).lower()
    )


async def test_plain_data_changes_say_nothing(tickets):
    result = await sql(
        tickets, "INSERT INTO tickets (id, subject) VALUES ('01JTESTTICKET000000000000A1', 'x')"
    )
    assert "warnings" not in result
