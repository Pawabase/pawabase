"""The published API reference: off until switched on, only the data API, the owner's options, and an optional password."""

import json

import pytest

from pawabase_server.apidocs import published
from pawabase_server.core.clients import ServiceError
from tests.platform.test_api_docs_data_plane import ENV, shop  # noqa: F401

REFERENCE = "/docs/v1/development/reference"


async def settings(api, **values):
    return await api.studio.patch(ENV, json={"settings": values})


async def test_nothing_is_published_until_it_is_switched_on(shop):  # noqa: F811
    assert (await shop.http.get(REFERENCE)).status_code == 404
    await settings(shop, public_docs=True)
    answer = await shop.http.get(REFERENCE)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["environment"] == "development" and body["api_url"]
    assert body["sections"] == list(published.DEFAULT_SECTIONS)
    paths = body["document"]["paths"]
    assert "/rest/v1/items" in paths and "/rest/v1/items/{id}/card" in paths
    # the whole user-facing API: every sign-in, storage and realtime endpoint, never the management or admin API
    assert {
        "/auth/v1/signup",
        "/auth/v1/token",
        "/auth/v1/recover",
        "/storage/v1/object/{bucket}/{key}",
        "/realtime/v1/publish",
    } <= set(paths)
    assert not any(p.startswith(("/admin/", "/platform/", "/internal/", "/studio/")) for p in paths)
    assert not any(p.startswith("/ai/") for p in paths)  # AI is off until the owner shows it
    kinds = {
        op["x-pawabase-kind"]
        for item in paths.values()
        for op in item.values()
        if isinstance(op, dict)
    }
    assert kinds == {"tables", "routes", "auth", "storage", "realtime"}


async def test_the_owner_chooses_the_title_the_parts_and_what_is_left_out(shop):  # noqa: F811
    await settings(
        shop,
        public_docs=True,
        api_docs={
            "title": "Shop API",
            "intro": "Hello.",
            "sections": ["tables", "auth"],
            "hidden": [],
        },
    )
    body = (await shop.http.get(REFERENCE)).json()
    assert body["title"] == "Shop API" and body["intro"] == "Hello."
    assert body["sections"] == ["tables", "auth"]
    assert not any(p.startswith("/storage/") for p in body["document"]["paths"])
    assert "/rest/v1/items/{id}/card" not in body["document"]["paths"]  # routes are not shown
    await settings(shop, api_docs={"hidden": ["items"]})
    assert "/rest/v1/items" not in (await shop.http.get(REFERENCE)).json()["document"]["paths"]
    await settings(shop, api_docs={"hidden": ["GET /items/{id}/card"]})
    paths = (await shop.http.get(REFERENCE)).json()["document"]["paths"]
    assert "/rest/v1/items" in paths and "/rest/v1/items/{id}/card" not in paths
    openapi = (await shop.http.get("/docs/v1/development/openapi.json")).json()
    assert "/rest/v1/items/{id}/card" not in openapi["paths"]


async def test_a_password_locks_it_and_is_stored_only_as_a_hash(shop):  # noqa: F811
    saved = await settings(shop, public_docs=True, api_docs_password="open sesame")
    stored = saved["settings"]["api_docs_password"]
    assert stored.startswith("scrypt$") and "open sesame" not in stored
    # sending the whole settings back (as Studio's form does) keeps the same hash
    again = await settings(shop, api_docs_password=stored)
    assert again["settings"]["api_docs_password"] == stored
    locked = await shop.http.get(REFERENCE)
    assert locked.status_code == 401 and "protected" in locked.text
    wrong = await shop.http.get(REFERENCE, headers={"x-docs-password": "nope"})
    assert wrong.status_code == 401 and "Wrong password" in wrong.text
    right = await shop.http.get(REFERENCE, headers={"x-docs-password": "open sesame"})
    assert right.status_code == 200
    assert "api_docs_password" not in right.text and "scrypt" not in right.text
    assert (await shop.http.get("/docs/v1/development/openapi.json")).status_code == 401
    assert (await shop.http.get("/docs/v1/development")).status_code == 401
    await settings(shop, api_docs_password=None)
    assert (await shop.http.get(REFERENCE)).status_code == 200


async def test_guessing_is_slowed_down(shop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(published, "_misses", {})
    await settings(shop, public_docs=True, api_docs_password="open sesame")
    for _ in range(published.MAX_MISSES):
        assert (await shop.http.get(REFERENCE, headers={"x-docs-password": "x"})).status_code == 401
    blocked = await shop.http.get(REFERENCE, headers={"x-docs-password": "open sesame"})
    assert blocked.status_code == 429


async def test_bad_options_are_refused(shop):  # noqa: F811
    for bad in (
        {"api_docs": {"sections": ["admin"]}},
        {"api_docs": {"colour": "red"}},
        {"api_docs_password": "abc"},
    ):
        with pytest.raises(ServiceError):
            await shop.studio.patch(ENV, json={"settings": bad})


async def test_studio_sees_what_it_can_choose_from(shop):  # noqa: F811
    await settings(shop, api_docs_password="open sesame")
    answer = await shop.studio.get(f"{ENV}/api-docs")
    assert answer["published"] is False and answer["protected"] is True
    assert answer["outline"] == {
        "tables": ["items"],
        "routes": ["GET /items/{id}/card"],
        "flows": [],
    }


async def test_studio_reads_the_whole_reference_published_or_not(shop):  # noqa: F811
    await settings(shop, api_docs={"sections": ["tables"], "hidden": ["items"], "title": "Shop API"})
    whole = await shop.studio.get(f"{ENV}/api-docs/reference")
    assert whole["published"] is False and whole["title"] == "Shop API"
    assert whole["sections"] == list(published.SECTIONS)
    paths = whole["document"]["paths"]
    assert "/rest/v1/items" in paths and "/rest/v1/items/{id}/card" in paths and "/auth/v1/token" in paths
    readers = await shop.studio.get(f"{ENV}/api-docs/reference", params={"as": "readers"})
    assert readers["sections"] == ["tables"] and "/rest/v1/items" not in readers["document"]["paths"]
    assert (await shop.http.get(REFERENCE)).status_code == 404  # still not public
    with pytest.raises(ServiceError):
        await shop.studio.get(f"{ENV}/api-docs/reference", params={"version": "latest"})


QUOTE = {
    "name": "quote",
    "description": "Price a basket.",
    "definition": {
        "nodes": [
            {
                "id": "start",
                "data": {"block": "trigger.http", "config": {"policy": "public"}},
                "position": {"x": 0, "y": 0},
            },
            {
                "id": "reply",
                "data": {
                    "block": "response.return",
                    "config": {
                        "status": 200,
                        "body": {"sku": "{{ input.sku }}", "n": "{{ input.qty }}"},
                    },
                },
                "position": {"x": 0, "y": 0},
            },
        ],
        "edges": [{"id": "start-reply", "source": "start", "target": "reply"}],
    },
}


async def test_flows_with_a_direct_http_trigger_are_listed_with_what_they_read(shop):  # noqa: F811
    await shop.studio.post(f"{ENV}/flows", json=QUOTE)
    await settings(shop, public_docs=True)
    body = (await shop.http.get(REFERENCE)).json()
    names = [f["name"] for f in body["flows"]]
    assert (
        "quote" in names and "item-card" not in names
    )  # a flow behind a route is a route, not a flow endpoint
    quote = next(f for f in body["flows"] if f["name"] == "quote")
    assert quote == {
        "name": "quote",
        "description": "Price a basket.",
        "method": "POST",
        "path": "/flows/v1/quote",
        "policy": "public",
        "input": ["qty", "sku"],
    }
    await settings(shop, api_docs={"hidden": ["flow:quote"]})
    assert (await shop.http.get(REFERENCE)).json()["flows"] == []
    outline = await shop.studio.get(f"{ENV}/api-docs")
    assert "quote" in outline["outline"]["flows"] and "js-sdk" in outline["languages"]


async def test_readers_ask_with_their_own_key_which_is_used_once_and_never_kept(
    shop,  # noqa: F811
    monkeypatch,
    caplog,
):  # noqa: F811
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from pawabase_server.ai import providers
    from pawabase_server.apidocs import assistant

    key = "sk-reader-secret-123"
    seen = {}

    def answer(messages, info):
        seen["prompt"] = str(messages)
        return ModelResponse(parts=[TextPart('Use `pawabase.from("items").perPage(20)`.')])

    def chat_model(kind, upstream, **options):
        seen.update(kind=kind, model=upstream, key=options["key"], custom=options["custom_address"])
        return FunctionModel(answer)

    async def list_models(client, kind, address, given):
        if given != key:
            raise providers.ProviderError(401, f"Incorrect API key provided: {given}")
        return [
            {"id": "chat-1", "kind": "chat", "label": "Chat one"},
            {"id": "embed-1", "kind": "embedding", "label": ""},
        ]

    monkeypatch.setattr(providers, "chat_model", chat_model)
    monkeypatch.setattr(providers, "list_models", list_models)
    monkeypatch.setattr(assistant, "_asked", {})
    ask, models = "/docs/v1/development/ask", "/docs/v1/development/ask/models"
    question = {
        "question": "how do I list items?",
        "provider": "openai",
        "key": key,
        "model": "chat-1",
    }
    await settings(shop, public_docs=True)
    assert (
        await shop.http.post(ask, json=question)
    ).status_code == 404  # the owner hasn't switched it on
    await settings(
        shop, api_docs={"ai": {"enabled": True, "per_hour": 3}}, api_docs_password="open sesame"
    )
    unlocked = {"x-docs-password": "open sesame"}
    reference = (await shop.http.get(REFERENCE, headers=unlocked)).json()
    assert reference["assistant"] is True
    assert (
        await shop.http.post(ask, json=question)
    ).status_code == 401  # the password still applies

    offered = (await shop.http.get("/docs/v1/development/ask/providers", headers=unlocked)).json()[
        "data"
    ]
    assert [p["id"] for p in offered] == list(assistant.READER_PROVIDERS)
    listed = await shop.http.post(models, json={"provider": "openai", "key": key}, headers=unlocked)
    assert listed.json()["data"] == [{"id": "chat-1", "label": "Chat one"}]  # chat models only
    wrong = await shop.http.post(
        models, json={"provider": "openai", "key": "sk-wrong"}, headers=unlocked
    )
    assert (
        wrong.status_code == 401 and "sk-wrong" not in wrong.text and "didn't accept" in wrong.text
    )
    odd = await shop.http.post(
        models, json={"provider": "openai_compatible", "key": key}, headers=unlocked
    )
    assert odd.status_code == 422  # no reader-chosen addresses

    answered = await shop.http.post(ask, json=question, headers=unlocked)
    assert answered.status_code == 200, answered.text
    assert "perPage" in answered.json()["answer"]
    assert (
        seen["kind"] == "openai"
        and seen["model"] == "chat-1"
        and seen["key"] == key
        and seen["custom"] == ""
    )
    assert "/rest/v1/items" in seen["prompt"] and key not in seen["prompt"]
    assert key not in caplog.text and "sk-wrong" not in caplog.text  # never logged

    stored = (await shop.studio.get(ENV))["settings"]
    assert key not in json.dumps(stored)  # never stored
    for _ in range(2):  # three answers an hour in all
        assert (await shop.http.post(ask, json=question, headers=unlocked)).status_code == 200
    capped = await shop.http.post(ask, json=question, headers=unlocked)
    assert capped.status_code == 429  # the owner's hourly cap


def test_options_keep_their_shape():
    from pawabase_server.apidocs.published import clean_options

    clean = clean_options(
        {"notes": {"items": " Things. "}, "default_language": "python-sdk", "try_it": False}
    )
    assert (
        clean["notes"] == {"items": "Things."}
        and clean["default_language"] == "python-sdk"
        and clean["try_it"] is False
    )
    assert clean["ai"] == {"enabled": False, "instructions": "", "per_hour": 60}
    for bad in ({"default_language": "cobol"}, {"ai": {"per_hour": 0}}, {"notes": {"x": 1}}):
        with pytest.raises(ValueError):
            clean_options(bad)


def test_a_route_without_declared_input_shows_what_its_flow_reads():
    from types import SimpleNamespace

    from pawabase_server.apidocs.published import route_inputs

    flow = SimpleNamespace(
        definition={
            "nodes": [
                {
                    "data": {
                        "config": {"stars": "{{ input.body.stars }}", "c": "$input.body.comment"}
                    }
                }
            ]
        }
    )
    declared = SimpleNamespace(
        method="post", path="/a", input_fields=[{"name": "x"}], handler="rate", handler_type="flow"
    )
    bare = SimpleNamespace(
        method="post",
        path="/tickets/{id}/rating",
        input_fields=None,
        input_schema=None,
        handler="rate",
        handler_type="flow",
    )
    assert route_inputs([declared, bare], {"rate": flow}) == {
        "POST /tickets/{id}/rating": ["comment", "stars"]
    }


def test_routes_are_routes_whatever_their_tags_and_never_made_up_tables():
    from types import SimpleNamespace

    from pawabase_server.apidocs.published import Shape, clean_options, published_document

    tagged = SimpleNamespace(
        method="GET", path="/shop/{store}/orders", name="shop.orders", tags=["shop"], enabled=True
    )
    named = SimpleNamespace(method="POST", path="/pos/sale", name="pos.sale", tags=[], enabled=True)
    document = {
        "paths": {
            "/rest/v1/shop/{store}/orders": {"get": {"tags": ["shop"]}},
            "/rest/v1/pos/sale": {"post": {"tags": ["pos"]}},
            "/rest/v1/items": {"get": {"tags": ["items"]}},
            "/rest/v1/legacy/thing": {"get": {"tags": ["legacy"]}},
        }
    }
    shaped = published_document(
        document, clean_options({}), "/rest/v1", Shape([tagged, named], {"items"})
    )["paths"]
    kinds = {path: op["x-pawabase-kind"] for path, item in shaped.items() for op in item.values()}
    groups = {
        path: op.get("x-pawabase-group") for path, item in shaped.items() for op in item.values()
    }
    assert kinds == {
        "/rest/v1/shop/{store}/orders": "routes",
        "/rest/v1/pos/sale": "routes",
        "/rest/v1/items": "tables",
        "/rest/v1/legacy/thing": "routes",  # not a table, so not made into one
    }
    assert groups["/rest/v1/shop/{store}/orders"] == "shop" and groups["/rest/v1/pos/sale"] == "pos"


def test_a_readers_bad_key_reads_as_theirs_to_fix():
    from pawabase_server.ai import providers
    from pawabase_server.apidocs import assistant

    gateway_style = providers.from_status(
        401, b'{"error": {"message": "Incorrect API key provided: sk-x"}}'
    )
    assert gateway_style.status == 502  # how the gateway reads it: its own key
    refused = assistant._refused("openai", gateway_style)
    assert refused.status_code == 401 and "sk-x" not in str(refused.detail)
    assert assistant._refused("groq", providers.from_status(429, b"{}")).status_code == 429
