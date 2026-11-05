"""Vector fields through the whole app: migrate, auto-embed on write, search by meaning. Real pgvector, fake embedding provider.

Needs ``PAWABASE_TEST_PGVECTOR_URL`` (see ``test_vectors.py``).
"""

import json
import os
import uuid

import httpx
import pytest

URL = os.environ.get("PAWABASE_TEST_PGVECTOR_URL", "")
pytestmark = pytest.mark.skipif(not URL, reason="needs PAWABASE_TEST_PGVECTOR_URL")
ENV = "/platform/v1/envs/development"


@pytest.fixture
def settings(tmp_path):
    from pawabase_server.settings import Settings

    return Settings(
        _env_file=None,
        app_env="testing",
        database_url=f"sqlite://{tmp_path}/api.db",
        db_generate_schemas=True,
        default_data_url=URL,
        storage_root=str(tmp_path / "objects"),
        code_path=str(tmp_path / "code"),
        public_url="http://gateway.test",
        inline_worker=True,
        change_capture=False,
        inline_scheduler=False,
        record_buffer_seconds=0,
    )


def embed_of(text):
    """A toy embedding: how much of each of three themes the text mentions."""
    lowered = text.lower()
    return [float(lowered.count("cat")), float(lowered.count("dog")), float(lowered.count("car"))]


@pytest.fixture
async def notes(api):
    table = f"notes_{uuid.uuid4().hex[:8]}"
    state = {"down": False, "calls": 0}

    def handler(request):
        body = json.loads(request.content)
        state["calls"] += 1
        if state["down"]:
            return httpx.Response(503, json={"error": {"message": "down"}})
        if str(request.url).endswith("/chat/completions"):
            state["prompt"] = body["messages"][0]["content"]
            return httpx.Response(
                200,
                json={
                    "id": "x",
                    "object": "chat.completion",
                    "created": 1,
                    "model": "toy",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": "from context"},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 11},
                },
            )
        return httpx.Response(
            200,
            json={
                "object": "list",
                "model": "toy",
                "data": [
                    {"object": "embedding", "index": i, "embedding": embed_of(t)}
                    for i, t in enumerate(body["input"])
                ],
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            },
        )

    await api.platform.outbound.aclose()
    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    await api.studio.post(
        f"{ENV}/ai/providers", json={"name": "fake", "kind": "openai", "key": "k"}
    )
    await api.studio.post(
        f"{ENV}/ai/models",
        json={
            "alias": "embed",
            "provider": "fake",
            "upstream": "toy",
            "kind": "embedding",
            "dimensions": 3,
        },
    )
    await api.studio.post(
        f"{ENV}/ai/models", json={"alias": "chat", "provider": "fake", "upstream": "toy-chat"}
    )
    resource = {
        "name": "notes",
        "table": table,
        "fields": [
            {"name": "title", "type": "string"},
            {"name": "body", "type": "text"},
            {
                "name": "embedding",
                "type": "vector",
                "dimensions": 3,
                "embed": {"model": "embed", "from": ["title", "body"]},
            },
        ],
        "indexes": [{"name": "by_meaning", "columns": ["embedding"], "method": "hnsw"}],
        "operations": {
            op: {"enabled": True, "policy": "public"}
            for op in ("list", "get", "create", "update", "delete")
        },
    }
    await api.studio.post(f"{ENV}/resources", json=resource)
    api.table, api.state = table, state
    api.anon = api.context_headers("development")
    migrated = await api.studio.post(f"{ENV}/resources/notes/migrate")
    api.migrated = migrated
    yield api
    source = await api.platform.sources.get(URL, alias="cleanup")
    await source.execute(f'DROP TABLE IF EXISTS "{table}"')


async def add(api, title, body=""):
    response = await api.http.post(
        "/rest/v1/notes", json={"title": title, "body": body}, headers=api.anon
    )
    assert response.status_code == 201, response.text
    return response.json()


async def test_a_record_is_embedded_on_write_and_found_by_meaning(notes):
    api = notes
    cat = await add(api, "Cat tips", "A cat likes a cat bed")
    await add(api, "Dog park", "dog dog")
    await add(api, "Car wash", "car")
    assert "embedding" not in cat  # a record's numbers are for searching, not echoing

    found = await api.http.post(
        "/rest/v1/notes/similar", json={"text": "cat", "limit": 3}, headers=api.anon
    )
    assert found.status_code == 200, found.text
    rows = found.json()["data"]
    assert [r["title"] for r in rows][0] == "Cat tips" and rows[0]["distance"] < rows[1][
        "distance"
    ] <= rows[2]["distance"]
    assert all("embedding" not in r for r in rows)

    near = await api.http.post(
        "/rest/v1/notes/similar", json={"vector": [0, 1, 0], "max_distance": 0.2}, headers=api.anon
    )
    assert [r["title"] for r in near.json()["data"]] == ["Dog park"]

    shown = (
        await api.http.get(f"/rest/v1/notes/{cat['id']}?vectors=true", headers=api.anon)
    ).json()
    assert (
        shown["embedding"] == [3.0, 0.0, 0.0]
        and "embedding"
        not in (await api.http.get(f"/rest/v1/notes/{cat['id']}", headers=api.anon)).json()
    )
    listing = (await api.http.get("/rest/v1/notes", headers=api.anon)).json()["data"]
    assert all("embedding" not in r for r in listing)
    selected = (
        await api.http.get("/rest/v1/notes?select=title,embedding", headers=api.anon)
    ).json()["data"]
    assert all(isinstance(r["embedding"], list) and len(r["embedding"]) == 3 for r in selected)


async def test_changing_the_source_text_re_embeds_and_other_edits_do_not(notes):
    api = notes
    note = await add(api, "Cat", "cat")
    calls = api.state["calls"]
    await api.http.patch(
        f"/rest/v1/notes/{note['id']}", json={"body": "dog dog dog"}, headers=api.anon
    )
    assert api.state["calls"] == calls + 1
    row = (await api.http.get(f"/rest/v1/notes/{note['id']}?vectors=true", headers=api.anon)).json()
    assert row["embedding"] == [1.0, 3.0, 0.0]  # title "Cat" still counts; the body changed
    after = api.state["calls"]
    other = await api.http.patch(f"/rest/v1/notes/{note['id']}", json={}, headers=api.anon)
    assert api.state["calls"] == after and other.status_code == 200


async def test_a_supplied_vector_is_kept_and_a_provider_outage_refuses_the_write(notes):
    api = notes
    mine = await api.http.post(
        "/rest/v1/notes", json={"title": "x", "embedding": [9, 9, 9]}, headers=api.anon
    )
    assert mine.status_code == 201
    shown = (
        await api.http.get(f"/rest/v1/notes/{mine.json()['id']}?vectors=true", headers=api.anon)
    ).json()
    assert shown["embedding"] == [9.0, 9.0, 9.0]
    api.state["down"] = True
    refused = await api.http.post("/rest/v1/notes", json={"title": "y"}, headers=api.anon)
    assert refused.status_code == 502 and "could not embed" in refused.text
    assert (await api.http.get("/rest/v1/notes?filter[title]=y", headers=api.anon)).json()[
        "data"
    ] == []
    short = await api.http.post(
        "/rest/v1/notes", json={"title": "z", "embedding": [1, 2]}, headers=api.anon
    )
    assert short.status_code == 422


async def test_a_bad_similarity_request_is_a_422_not_a_500(notes):
    api = notes
    both = await api.http.post(
        "/rest/v1/notes/similar", json={"text": "a", "vector": [1, 0, 0]}, headers=api.anon
    )
    neither = await api.http.post("/rest/v1/notes/similar", json={}, headers=api.anon)
    wrong = await api.http.post("/rest/v1/notes/similar", json={"vector": [1, 0]}, headers=api.anon)
    field = await api.http.post(
        "/rest/v1/notes/similar", json={"vector": [1, 0, 0], "field": "title"}, headers=api.anon
    )
    assert [r.status_code for r in (both, neither, wrong, field)] == [422, 422, 422, 422]


async def test_flows_search_by_meaning_and_answer_from_the_records(notes):
    api = notes
    await add(api, "Cats", "cat cat cat purr")
    await add(api, "Dogs", "dog bark")

    def n(i, block, **config):
        return {"id": i, "data": {"block": block, "config": config}, "position": {"x": 0, "y": 0}}

    nodes = [
        n("start", "trigger.manual"),
        n("find", "ai.search", resource="notes", text="{{ input.q }}", limit=1),
        n(
            "ask",
            "ai.answer",
            question="{{ input.q }}",
            resource="notes",
            model="chat",
            fields=["title", "body"],
            top_k=1,
        ),
    ]
    edges = [
        {"id": "a", "source": "start", "target": "find"},
        {"id": "b", "source": "find", "target": "ask"},
    ]
    await api.studio.post(
        f"{ENV}/flows", json={"name": "rag", "definition": {"nodes": nodes, "edges": edges}}
    )
    run = await api.studio.post(f"{ENV}/flows/rag/run", json={"input": {"q": "tell me about cat"}})
    assert run["status"] == "succeeded", run
    found = next(s for s in run["trace"] if s["node"] == "find")["output"]
    assert [r["title"] for r in found["data"]] == ["Cats"] and "embedding" not in found["data"][0]
    answer = next(s for s in run["trace"] if s["node"] == "ask")["output"]
    assert answer["text"] == "from context" and [r["title"] for r in answer["sources"]] == ["Cats"]
    assert (
        "title: Cats" in api.state["prompt"]
        and "Dogs" not in api.state["prompt"]
        and "only the context" in api.state["prompt"]
    )


async def test_existing_records_are_embedded_by_a_backfill(notes):
    api = notes
    # Records written while the model was down are refused, so make some without the model: supply a null vector directly.
    from pawabase_server.data.store import ResourceStore  # noqa: F401

    state = await api.platform.state("development")
    store = await state.store("notes")
    await store.create({"title": "Cat", "body": "cat"})
    await store.create({"title": "Dog", "body": "dog"})
    await store.create({"title": "", "body": ""})
    done = await api.studio.post(f"{ENV}/ai/backfill/notes")
    assert done["embedded"] == 2 and done["skipped_empty"] == 1 and done["remaining"] == 1
    again = await api.studio.post(f"{ENV}/ai/backfill/notes")
    assert again["embedded"] == 0
    found = await api.http.post(
        "/rest/v1/notes/similar", json={"text": "dog", "limit": 1}, headers=api.anon
    )
    assert found.json()["data"][0]["title"] == "Dog"


async def test_studio_lists_vector_fields_and_searches_by_meaning(notes):
    api = notes
    await add(api, "Cats", "cat cat")
    await add(api, "Dogs", "dog")
    listed = (await api.studio.get(f"{ENV}/ai/vectors"))["data"]
    assert listed == [
        {
            "resource": "notes",
            "field": "embedding",
            "dimensions": 3,
            "embed": {"model": "embed", "from": ["title", "body"]},
            "rows": 2,
            "missing": 0,
        }
    ]
    found = await api.studio.post(f"{ENV}/ai/search/notes", json={"text": "dog", "limit": 1})
    assert (
        [r["title"] for r in found["data"]] == ["Dogs"]
        and "embedding" not in found["data"][0]
        and found["data"][0]["distance"] < 0.01
    )
