"""Knowledge bases end to end: documents become searchable chunks, private ones stay private, flows and
agents can use them. Real pgvector, fake embeddings and model.

Needs ``PAWABASE_TEST_PGVECTOR_URL`` (see ``test_vectors.py``).
"""

import asyncio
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
    return [
        float(lowered.count("cat") or 0.01),
        float(lowered.count("dog")),
        float(lowered.count("car")),
    ]


class Fake:
    """Plays the embedding model and, for agents, the chat model."""

    def __init__(self):
        self.turns = []
        self.chats = []
        self.down = False

    def __call__(self, request):
        body = json.loads(request.content)
        if self.down:
            return httpx.Response(503, json={"error": {"message": "the model is down"}})
        if str(request.url).endswith("/embeddings"):
            given = body["input"] if isinstance(body["input"], list) else [body["input"]]
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "model": "toy-embed",
                    "data": [
                        {"object": "embedding", "index": i, "embedding": embed_of(text)}
                        for i, text in enumerate(given)
                    ],
                    "usage": {"prompt_tokens": 1, "total_tokens": 1},
                },
            )
        self.chats.append(body)
        turn = self.turns.pop(0) if self.turns else "done"
        calls = turn if isinstance(turn, list) else []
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
                        "finish_reason": "tool_calls" if calls else "stop",
                        "message": {
                            "role": "assistant",
                            "content": turn if isinstance(turn, str) else None,
                            **(
                                {
                                    "tool_calls": [
                                        {
                                            "id": f"call_{i}",
                                            "type": "function",
                                            "function": {
                                                "name": name,
                                                "arguments": json.dumps(args),
                                            },
                                        }
                                        for i, (name, args) in enumerate(calls)
                                    ]
                                }
                                if calls
                                else {}
                            ),
                        },
                    }
                ],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
            },
        )


@pytest.fixture
async def fake(api):
    player = Fake()
    await api.platform.outbound.aclose()
    api.platform.outbound = httpx.AsyncClient(transport=httpx.MockTransport(player))
    await api.studio.post(
        f"{ENV}/ai/providers", json={"name": "fake", "kind": "openai", "key": "k"}
    )
    await api.studio.post(
        f"{ENV}/ai/models", json={"alias": "chat", "provider": "fake", "upstream": "toy"}
    )
    await api.studio.post(
        f"{ENV}/ai/models",
        json={
            "alias": "embed",
            "provider": "fake",
            "upstream": "toy-embed",
            "kind": "embedding",
            "dimensions": 3,
        },
    )
    return player


@pytest.fixture
async def base(api, fake):
    """A knowledge base with a name of its own: the database outlives each test."""
    name = f"kb{uuid.uuid4().hex[:8]}"
    await api.studio.post(
        f"{ENV}/knowledge-bases",
        json={"name": name, "embedding_model": "embed", "policy": "authenticated"},
    )
    yield name
    await api.studio.delete(f"{ENV}/knowledge-bases/{name}")


async def documents(api, base):
    """The base's documents, once none of them is still being worked on: embedding happens in the background."""
    for _ in range(200):
        listed = (await api.studio.get(f"{ENV}/knowledge-bases/{base}/documents"))["data"]
        if not {d["status"] for d in listed} & {"pending", "processing"}:
            return listed
        await asyncio.sleep(0.05)
    raise AssertionError(f"still working: {listed}")


async def add(api, base, **body):
    made = await api.studio.post(f"{ENV}/knowledge-bases/{base}/documents", json=body)
    await documents(api, base)
    return made


async def search(api, base, query, **extra):
    found = await api.studio.post(
        f"{ENV}/knowledge-bases/{base}/search", json={"query": query, **extra}
    )
    return found["data"]


async def test_a_document_becomes_searchable_by_meaning_and_by_words(api, base):
    cats = await add(api, base, title="Cats", text="Cats cats cats sleep all day.")
    await add(api, base, title="Cars", text="Cars need oil and a car needs tyres.")
    listed = await documents(api, base)
    assert {d["status"] for d in listed} == {"ready"}
    assert "content" not in listed[0]

    by_meaning = await search(api, base, "cat")
    assert by_meaning[0]["document_id"] == cats["id"] and by_meaning[0]["title"] == "Cats"
    by_words = await search(api, base, "tyres")
    assert "tyres" in by_words[0]["text"]


async def test_a_long_document_is_split_and_deleting_it_removes_every_piece(api, base):
    words = " ".join(f"Sentence number {i} is about a cat." for i in range(200))
    made = await add(api, base, text=words)
    assert (await documents(api, base))[0]["chunks"] > 3
    assert await search(api, base, "cat", limit=20)

    await api.studio.delete(f"{ENV}/knowledge-bases/{base}/documents/{made['id']}")
    assert await search(api, base, "cat", limit=20) == []


async def test_the_same_source_replaces_what_was_there(api, base):
    first = await add(api, base, title="Page", text="An old note about a dog.", source="page-1")
    second = await add(api, base, title="Page", text="A new note about a cat.", source="page-1")
    assert second["id"] == first["id"]
    found = await search(api, base, "note", limit=20)
    assert [r["text"] for r in found] == ["A new note about a cat."]


async def test_a_file_upload_is_read_for_its_text(api, base):
    response = await api.http.post(
        f"{ENV}/knowledge-bases/{base}/documents",
        files={
            "file": ("guide.html", b"<html><body><h1>Guide</h1><p>Dogs bark.</p></body></html>")
        },
        headers=api.studio.headers(),
    )
    assert response.status_code == 201, response.text
    assert response.json()["title"] == "guide.html"
    await documents(api, base)
    assert "Dogs bark" in (await search(api, base, "dog"))[0]["text"]

    bad = await api.http.post(
        f"{ENV}/knowledge-bases/{base}/documents",
        files={"file": ("broken.pdf", b"this is not a pdf")},
        headers=api.studio.headers(),
    )
    assert bad.status_code == 422


async def test_a_model_failure_is_recorded_on_the_document_and_a_retry_recovers(api, base, fake):
    await add(api, base, text="A first note about a car.")
    fake.down = True
    made = await add(api, base, text="A note about a dog.")
    failed = next(d for d in await documents(api, base) if d["id"] == made["id"])
    assert failed["status"] == "failed" and failed["error"]

    fake.down = False
    await api.studio.post(f"{ENV}/knowledge-bases/{base}/documents/{made['id']}/reindex")
    assert next(d for d in await documents(api, base) if d["id"] == made["id"])["status"] == "ready"


async def test_a_private_document_only_turns_up_for_its_owner(api, base):
    alice = api.user_headers("development", user_id="alice")
    bob = api.user_headers("development", user_id="bob")
    await add(api, base, title="Shared", text="A shared note about a cat.")
    made = await api.http.post(
        f"/ai/v1/knowledge/{base}/documents",
        json={"title": "Mine", "text": "Alice's private note about a cat."},
        headers=alice,
    )
    assert made.status_code == 201, made.text
    document = made.json()["id"]
    await documents(api, base)

    async def titles(headers):
        found = await api.http.post(
            f"/ai/v1/knowledge/{base}/search", json={"query": "cat"}, headers=headers
        )
        assert found.status_code == 200, found.text
        return {r["title"] for r in found.json()["data"]}

    assert await titles(alice) == {"Shared", "Mine"}
    assert await titles(bob) == {"Shared"}

    # Claiming to be the owner in the request changes nothing.
    sneaky = await api.http.post(
        f"/ai/v1/knowledge/{base}/documents",
        json={"title": "Planted", "text": "A planted note about a cat.", "owner_id": "alice"},
        headers=bob,
    )
    assert sneaky.status_code == 201
    await documents(api, base)
    assert "Planted" not in await titles(alice)

    assert (
        await api.http.get(f"/ai/v1/knowledge/{base}/documents/{document}", headers=alice)
    ).status_code == 200
    assert (
        await api.http.get(f"/ai/v1/knowledge/{base}/documents/{document}", headers=bob)
    ).status_code == 404


async def test_someone_elses_private_documents_cant_crowd_out_your_results(api, base):
    for i in range(30):
        await add(
            api, base, title=f"Theirs {i}", text="cat cat cat", owner_id="them", source=f"t{i}"
        )
    await add(api, base, title="Shared", text="A note with one cat in it.")
    found = await api.http.post(
        f"/ai/v1/knowledge/{base}/search",
        json={"query": "cat", "limit": 3},
        headers=api.user_headers("development", user_id="me"),
    )
    assert [r["title"] for r in found.json()["data"]] == ["Shared"]


async def test_its_policy_decides_who_may_search(api, base):
    anon = await api.http.post(
        f"/ai/v1/knowledge/{base}/search",
        json={"query": "cat"},
        headers=api.context_headers("development"),
    )
    assert anon.status_code == 401
    missing = await api.http.post(
        "/ai/v1/knowledge/nothing_here/search",
        json={"query": "cat"},
        headers=api.user_headers("development", user_id="1"),
    )
    assert missing.status_code == 404


async def test_its_table_isnt_part_of_the_public_data_api(api, base):
    await add(api, base, text="A note about a cat.")
    table = f"kb_{base}"
    public = await api.http.get(
        f"/rest/v1/{table}", headers=api.context_headers("development", role="service")
    )
    assert public.status_code in (403, 404), public.text
    vectors = await api.studio.get(f"{ENV}/ai/vectors")
    assert table not in {v["resource"] for v in vectors["data"]}
    listed = await api.studio.get(f"{ENV}/resources")
    assert table not in {r["name"] for r in listed["data"]}
    catalog = await api.studio.get(f"{ENV}/agent-tools")
    assert table not in {t["name"] for t in catalog["tables"]}


async def test_promoting_and_exporting_leave_its_table_to_make_itself(api, base):
    await add(api, base, text="A note about a cat.")
    blueprint = await api.studio.get(f"{ENV}/blueprint")
    definitions = blueprint["definitions"]
    assert base in {b["name"] for b in definitions["knowledge-bases"]}
    assert f"kb_{base}" not in {r["name"] for r in definitions.get("resources", [])}


async def test_deleting_a_base_takes_its_table_and_documents_with_it(api, fake):
    name = f"kb{uuid.uuid4().hex[:8]}"
    await api.studio.post(f"{ENV}/knowledge-bases", json={"name": name, "embedding_model": "embed"})
    await add(api, name, text="A note about a cat.")
    assert await search(api, name, "cat")
    await api.studio.delete(f"{ENV}/knowledge-bases/{name}")
    gone = await api.studio.request_raw("GET", f"{ENV}/resources/kb_{name}")
    assert gone["status"] == 404

    await api.studio.post(f"{ENV}/knowledge-bases", json={"name": name, "embedding_model": "embed"})
    assert (await api.studio.get(f"{ENV}/knowledge-bases/{name}/documents"))["data"] == []
    assert await search(api, name, "cat") == []
    await api.studio.delete(f"{ENV}/knowledge-bases/{name}")


async def test_a_second_environment_on_the_same_database_can_have_knowledge_too(api, base):
    """pgvector is one extension per database, however many environments share it."""
    await add(api, base, text="A note about a cat in the first environment.")
    other = f"env{uuid.uuid4().hex[:8]}"
    await api.studio.post("/platform/v1/envs", json={"name": other})
    there = f"/platform/v1/envs/{other}"
    await api.studio.post(
        f"{there}/ai/providers", json={"name": "fake", "kind": "openai", "key": "k"}
    )
    await api.studio.post(
        f"{there}/ai/models",
        json={
            "alias": "embed",
            "provider": "fake",
            "upstream": "toy-embed",
            "kind": "embedding",
            "dimensions": 3,
        },
    )
    await api.studio.post(
        f"{there}/knowledge-bases", json={"name": "notes", "embedding_model": "embed"}
    )
    await api.studio.post(
        f"{there}/knowledge-bases/notes/documents", json={"text": "Another note about a cat."}
    )
    for _ in range(200):
        listed = (await api.studio.get(f"{there}/knowledge-bases/notes/documents"))["data"]
        if listed[0]["status"] not in ("pending", "processing"):
            break
        await asyncio.sleep(0.05)
    assert listed[0]["status"] == "ready", listed[0]
    found = await api.studio.post(f"{there}/knowledge-bases/notes/search", json={"query": "cat"})
    assert [r["text"] for r in found["data"]] == ["Another note about a cat."]


def node(node_id, block, **config):
    return {"id": node_id, "data": {"block": block, "config": config}, "position": {"x": 0, "y": 0}}


def edge(a, b):
    return {"id": f"{a}-{b}", "source": a, "target": b}


async def test_flows_can_add_to_a_base_and_search_it(api, base):
    suffix = uuid.uuid4().hex[:8]
    await api.studio.post(
        f"{ENV}/flows",
        json={
            "name": f"remember_{suffix}",
            "definition": {
                "nodes": [
                    node("start", "trigger.manual"),
                    node(
                        "add",
                        "ai.knowledge.add",
                        base=base,
                        text="{{ input.note }}",
                        title="From a flow",
                        source="flow-note",
                    ),
                ],
                "edges": [edge("start", "add")],
            },
        },
    )
    await api.studio.post(
        f"{ENV}/flows",
        json={
            "name": f"recall_{suffix}",
            "definition": {
                "nodes": [
                    node("start", "trigger.manual"),
                    node("find", "ai.knowledge.search", base=base, query="{{ input.q }}"),
                ],
                "edges": [edge("start", "find")],
            },
        },
    )
    added = await api.studio.post(
        f"{ENV}/flows/remember_{suffix}/run", json={"input": {"note": "A cat in a flow."}}
    )
    assert added["status"] == "succeeded", added
    await documents(api, base)
    found = await api.studio.post(f"{ENV}/flows/recall_{suffix}/run", json={"input": {"q": "cat"}})
    assert found["status"] == "succeeded", found
    assert found["result"]["results"][0]["title"] == "From a flow"


async def test_an_agent_answers_from_a_base_and_outside_reads_stay_marked(api, base, fake):
    await add(api, base, title="Refunds", text="A cat may be refunded within 30 days.")
    name = f"a{uuid.uuid4().hex[:8]}"
    await api.studio.post(
        f"{ENV}/agents",
        json={"name": name, "model": "chat", "instructions": "Be helpful.", "knowledge": [base]},
    )
    fake.turns = [[("search_knowledge", {"query": "cat refund"})], "Within 30 days."]
    done = await api.studio.post(f"{ENV}/agents/{name}/runs", json={"input": "Refunds?"})
    assert done["status"] == "done" and done["output"] == "Within 30 days."
    tool_message = next(m for m in fake.chats[-1]["messages"] if m["role"] == "tool")
    assert "refunded within 30 days" in tool_message["content"]
    await api.studio.delete(f"{ENV}/agents/{name}")


async def test_an_agent_searching_for_a_user_doesnt_see_someone_elses_documents(api, base, fake):
    await add(api, base, title="Hers", text="Her private note about a cat.", owner_id="her")
    await add(api, base, title="Shared", text="A shared note about a cat.")
    name = f"a{uuid.uuid4().hex[:8]}"
    await api.studio.post(
        f"{ENV}/agents",
        json={
            "name": name,
            "model": "chat",
            "knowledge": [base],
            "policy": "authenticated",
            "run_as": "caller",
        },
    )
    fake.turns = [[("search_knowledge", {"query": "cat"})], "Found."]
    response = await api.http.post(
        f"/ai/v1/agents/{name}/runs",
        json={"input": "What's there?"},
        headers=api.user_headers("development", user_id="someone"),
    )
    assert response.status_code == 201, response.text
    tool_message = next(m for m in fake.chats[-1]["messages"] if m["role"] == "tool")
    assert "A shared note" in tool_message["content"]
    assert "private note" not in tool_message["content"]
    await api.studio.delete(f"{ENV}/agents/{name}")
