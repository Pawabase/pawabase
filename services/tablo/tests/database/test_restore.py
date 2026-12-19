"""A restore puts a backup back as given: integer keys, knowledge tables, nulls and timestamps."""

import pytest

from tests.conftest import ServiceError

ENV = "/platform/v1/envs/development"
RESTORE = {"x-pawabase-origin": "restore"}


async def test_integer_keys_are_only_created_on_restore(api):
    body = {"name": "legacy", "id_type": "integer", "fields": [{"name": "title", "type": "string"}]}
    with pytest.raises(ServiceError) as err:
        await api.studio.post(f"{ENV}/resources", json=body)
    assert err.value.status == 422
    made = await api.studio.post(f"{ENV}/resources", json=body, headers=RESTORE)
    assert made["id_type"] == "integer"


async def test_restore_lists_knowledge_tables(api):
    await api.studio.post(
        f"{ENV}/resources",
        json={"name": "kb_docs", "tags": ["knowledge"], "fields": [{"name": "title", "type": "string"}]},
    )
    hidden = await api.studio.get(f"{ENV}/resources")
    assert all(row["name"] != "kb_docs" for row in hidden["data"])
    shown = await api.studio.get(f"{ENV}/resources", headers=RESTORE)
    assert any(row["name"] == "kb_docs" for row in shown["data"])


async def test_restore_import_keeps_ids_nulls_and_timestamps(api):
    await api.studio.post(
        f"{ENV}/resources",
        json={
            "name": "notes",
            "fields": [
                {"name": "title", "type": "string", "required": True},
                {"name": "stars", "type": "integer", "nullable": True, "default": 0},
            ],
        },
    )
    await api.studio.post(f"{ENV}/resources/notes/migrate")
    stamp = "2020-01-02T03:04:05+00:00"
    kept = "01ARZ3NDEKTSV4RRFFQ69G5FAV"
    done = await api.studio.post(
        f"{ENV}/resources/notes/import",
        json={"mode": "upsert", "rows": [{"id": kept, "title": "one", "stars": None, "created_at": stamp, "updated_at": stamp}]},
        headers=RESTORE,
    )
    assert done["created"] == 1 and done["failed"] == 0
    [row] = (await api.studio.get(f"{ENV}/resources/notes/records"))["data"]
    assert row["id"] == kept and row["stars"] is None
    assert str(row["created_at"]).startswith("2020-01-02")


async def test_a_transaction_writes_together(api):
    await api.studio.post(
        f"{ENV}/resources",
        json={"name": "notes", "fields": [{"name": "title", "type": "string", "required": True}, {"name": "views", "type": "integer", "default": 0}]},
    )
    await api.studio.post(f"{ENV}/resources/notes/migrate")
    answer = await api.studio.post(
        "/internal/v1/transaction",
        json={"env": "development", "operations": [{"op": "create", "resource": "notes", "data": {"title": "one"}}], "actor": "flow"},
    )
    created = answer["results"][0]
    bumped = await api.studio.post(
        "/internal/v1/transaction",
        json={"env": "development", "operations": [{"op": "increment", "resource": "notes", "id": created["id"], "data": {"views": 2}}]},
    )
    assert bumped["results"][0]["views"] == 2
