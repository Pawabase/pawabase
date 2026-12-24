"""The table editor lists every schema. Only public, and the schema Pawabase manages, can be changed."""

from tests.conftest import ServiceError, postgres_only

ENV = "/rest/v1/manage"


@postgres_only
async def test_other_schemas_are_listed_locked_and_readable(api):
    source = await (await api.platform.state()).source()
    await source.execute("CREATE SCHEMA IF NOT EXISTS archive")
    await source.execute('CREATE TABLE archive.kept ("id" integer)')
    try:
        overview = await api.studio.get(f"{ENV}/database")
        schemas = {item["name"]: item["locked"] for item in overview["schemas"]}
        assert schemas["archive"] is True
        assert schemas["public"] is False
        own = overview["schema"]
        assert schemas[own] is False
        listed = [item for item in overview["tables"] if item["schema"] == "archive"]
        assert listed == [{"name": "kept", "schema": "archive", "locked": True, "resource": None}]

        described = await api.studio.get(f"{ENV}/database/tables/kept", params={"schema": "archive"})
        assert described["locked"] is True
        assert [column["name"] for column in described["columns"]] == ["id"]
        rows = await api.studio.get(f"{ENV}/database/tables/kept/rows", params={"schema": "archive"})
        assert rows["data"] == []

        try:
            await api.studio.delete(f"{ENV}/database/tables/kept", params={"schema": "archive"})
        except ServiceError as exc:
            assert exc.status == 403
        else:
            raise AssertionError("a locked schema accepted a drop")
        still = await api.studio.get(f"{ENV}/database/tables/kept", params={"schema": "archive"})
        assert still["name"] == "kept"
    finally:
        await source.execute("DROP TABLE IF EXISTS archive.kept")
        await source.execute("DROP SCHEMA IF EXISTS archive")


async def test_secret_columns_are_masked_in_locked_schemas(api):
    from tablo.engine import inspect as db_inspect

    row = {"id": 1, "email": "a@b.c", "password_hash": "abc", "api_token": "t", "token_type": None, "public_key": "pk"}
    masked = db_inspect.mask_secrets(row)
    assert masked["email"] == "a@b.c" and masked["public_key"] == "pk" and masked["token_type"] is None
    assert masked["password_hash"] == db_inspect.MASK and masked["api_token"] == db_inspect.MASK


@postgres_only
async def test_the_studio_login_sees_every_schema_and_only_reads(api):
    """With a read-only login that can enter every schema, tables the connection tablo works as cannot read are offered, and opening one works."""
    source = await (await api.platform.state()).source()
    await source.execute("CREATE SCHEMA IF NOT EXISTS vault")
    await source.execute('CREATE TABLE vault.accounts ("id" integer, "email" text, "password_hash" text)')
    await source.execute("INSERT INTO vault.accounts VALUES (1, 'a@b.c', 'secret-hash')")
    try:
        # the test connection can read everything, so it stands for the studio login here
        api.platform.settings.studio_database_url = api.platform.settings.database_url
        overview = await api.studio.get(f"{ENV}/database")
        assert any(t["schema"] == "vault" and t["name"] == "accounts" for t in overview["tables"])
        rows = await api.studio.get(f"{ENV}/database/tables/accounts/rows", params={"schema": "vault"})
        assert rows["data"][0]["email"] == "a@b.c"
        assert rows["data"][0]["password_hash"] != "secret-hash"
    finally:
        api.platform.settings.studio_database_url = ""
        await source.execute("DROP TABLE IF EXISTS vault.accounts")
        await source.execute("DROP SCHEMA IF EXISTS vault")
