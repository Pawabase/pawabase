"""The Explorer's document for an environment: tables, custom routes, every possible response."""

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


def node(node_id, block, **config):
    return {"id": node_id, "data": {"block": block, "config": config}, "position": {"x": 0, "y": 0}}


def edge(source, target, handle=None):
    return {
        "id": f"{source}-{target}",
        "source": source,
        "target": target,
        **({"sourceHandle": handle} if handle else {}),
    }


LOOKUP = {
    "name": "item-card",
    "definition": {
        "nodes": [
            node("start", "trigger.http", method="GET", path="/items/{id}/card"),
            node("item", "resource.get", resource="items", id="{{ input.params.id }}"),
            node("missing", "error.raise", status=404, code="no_item", message="No such item."),
            node("reply", "response.return", body={"item": "{{ steps.item.output }}", "ok": True}),
        ],
        "edges": [edge("start", "item"), edge("item", "reply")],
    },
}


@pytest.fixture
async def shop(api):
    await api.studio.post(f"{ENV}/resources", json=ITEMS)
    await api.studio.post(f"{ENV}/resources/items/migrate")
    await api.studio.post(f"{ENV}/flows", json=LOOKUP)
    await api.studio.post(
        f"{ENV}/routes",
        json={
            "method": "GET",
            "path": "/items/{id}/card",
            "handler": "item-card",
            "policy": "public",
            "name": "Item card",
        },
    )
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


async def test_custom_routes_read_their_flow(shop):
    document = await shop.studio.get(f"{ENV}/openapi")
    operation = document["paths"]["/rest/v1/items/{id}/card"]["get"]
    ok = operation["responses"]["200"]["content"]["application/json"]
    assert ok["schema"]["properties"]["item"]["$ref"].endswith("/Items")
    assert ok["examples"]["typical"]["value"]["item"]["sku"]
    missing = operation["responses"]["404"]["content"]["application/json"]["examples"]
    assert missing["no_item"]["value"] == {"error": "no_item", "message": "No such item."}
