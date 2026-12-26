"""The Explorer's document for an environment: tables, and every possible response."""

import pytest

ENV = "/platform/v1/envs/development"

ITEMS = {
    "name": "items",
    "description": "Things for sale.",
    "fields": [
        {"name": "sku", "type": "string", "required": True, "unique": True, "max_length": 20},
        {"name": "title", "type": "string", "required": True},
        {"name": "price", "type": "number", "minimum": 0, "default": 0},
        {"name": "status", "type": "string", "enum": ["draft", "live"], "default": "draft"},
    ],
    "operations": {
        "list": {"enabled": True, "policy": "public"},
        "get": {"enabled": True, "policy": "public"},
        "create": {"enabled": True, "policy": "authenticated"},
        "update": {"enabled": True, "policy": "authenticated"},
        "delete": {"enabled": True, "policy": "authenticated"},
    },
}


@pytest.fixture
async def shop(api):
    await api.studio.post(f"{ENV}/resources", json=ITEMS)
    await api.studio.post(f"{ENV}/resources/items/migrate")
    return api


async def test_tables_document_examples_filters_and_every_error(shop):
    document = await shop.studio.get(f"{ENV}/openapi")
    listing = document["paths"]["/rest/v1/items"]["get"]
    names = {p["name"] for p in listing["parameters"]}
    assert {"filter[sku]", "filter[status]", "page", "per_page", "sort"} <= names
    assert {"200", "400", "401", "403", "422", "429", "500"} <= set(listing["responses"])
    ok = listing["responses"]["200"]["content"]["application/json"]
    assert ok["examples"]["record"]["value"]["data"][0]["sku"]
    gateway_401 = listing["responses"]["401"]["content"]["application/json"]["examples"]
    assert gateway_401["missing_api_key"]["value"]["error"] == "missing_api_key"

    create = document["paths"]["/rest/v1/items"]["post"]
    assert {"201", "403", "409", "413", "422"} <= set(create["responses"])
    body = create["requestBody"]["content"]["application/json"]
    assert body["examples"]["minimal"]["value"].keys() >= {"sku", "title"}
    assert "created_at" not in body["examples"]["complete"]["value"]
    assert create["responses"]["409"]["content"]["application/json"]["examples"]["unique_violation"]

    record = document["components"]["schemas"]["Items"]["properties"]
    assert record["created_at"]["readOnly"] and record["id"]["readOnly"]
