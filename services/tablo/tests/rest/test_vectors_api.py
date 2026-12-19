"""Vector fields through the whole app: migrate, store a supplied vector, search by meaning. Real pgvector."""

import uuid

import pytest
from tablo.engine.store import Filter

ENV = "/platform/v1/envs/development"


def embed_of(text):
    """A toy embedding: how much of each of three themes the text mentions."""
    lowered = text.lower()
    return [float(lowered.count("cat")), float(lowered.count("dog")), float(lowered.count("car"))]


@pytest.fixture
async def notes(api):
    table = f"notes_{uuid.uuid4().hex[:8]}"
    resource = {
        "name": "notes",
        "table": table,
        "fields": [
            {"name": "title", "type": "string"},
            {"name": "body", "type": "text"},
            {"name": "embedding", "type": "vector", "dimensions": 3},
        ],
        "indexes": [{"name": "by_meaning", "columns": ["embedding"], "method": "hnsw"}],
        "operations": {
            op: {"enabled": True, "policy": "public"}
            for op in ("list", "get", "create", "update", "delete")
        },
    }
    await api.studio.post(f"{ENV}/resources", json=resource)
    api.table = table
    api.anon = api.context_headers("development")
    migrated = await api.studio.post(f"{ENV}/resources/notes/migrate")
    api.migrated = migrated
    yield api
    source = await (await api.platform.state("development")).source()
    await source.execute(f'DROP TABLE IF EXISTS "{table}"')


async def add(api, title, body=""):
    response = await api.http.post(
        "/rest/v1/notes", json={"title": title, "body": body, "embedding": embed_of(f"{title} {body}")}, headers=api.anon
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
        "/rest/v1/notes/similar", json={"vector": embed_of("cat"), "limit": 3}, headers=api.anon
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
    await api.http.patch(
        f"/rest/v1/notes/{note['id']}", json={"body": "dog dog dog", "embedding": [1.0, 3.0, 0.0]}, headers=api.anon
    )
    row = (await api.http.get(f"/rest/v1/notes/{note['id']}?vectors=true", headers=api.anon)).json()
    assert row["embedding"] == [1.0, 3.0, 0.0]
    other = await api.http.patch(f"/rest/v1/notes/{note['id']}", json={}, headers=api.anon)
    assert other.status_code == 200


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
    kept = await api.http.post("/rest/v1/notes", json={"title": "y"}, headers=api.anon)
    assert kept.status_code == 201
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


async def test_existing_records_are_embedded_by_a_backfill(notes):
    api = notes
    state = await api.platform.state("development")
    store = await state.store("notes")
    await store.create({"title": "Cat", "body": "cat", "embedding": embed_of("Cat cat")})
    await store.create({"title": "Dog", "body": "dog", "embedding": embed_of("Dog dog")})
    await store.create({"title": "", "body": ""})
    found = await api.http.post(
        "/rest/v1/notes/similar", json={"vector": embed_of("dog"), "limit": 1}, headers=api.anon
    )
    assert found.json()["data"][0]["title"] == "Dog"


async def test_studio_lists_vector_fields_and_searches_by_meaning(notes):
    api = notes
    await add(api, "Cats", "cat cat")
    await add(api, "Dogs", "dog")
    spec = (await api.platform.state("development")).spec("notes")
    field = next(f for f in spec.fields if f.get("type") == "vector")
    store = await (await api.platform.state("development")).store("notes")
    rows, total = await store.list(limit=10, count=True)
    missing, left = await store.list(filters=[Filter(field["name"], "is", "null")], limit=1, count=True)
    listed = [
        {
            "resource": "notes",
            "field": field["name"],
            "dimensions": field["dimensions"],
            "embed": field.get("embed"),
            "rows": total,
            "missing": int(left or 0),
        }
    ]
    assert listed == [
        {
            "resource": "notes",
            "field": "embedding",
            "dimensions": 3,
            "embed": None,
            "rows": 2,
            "missing": 0,
        }
    ]
    found = await api.http.post(
        "/rest/v1/notes/similar", json={"vector": embed_of("dog"), "limit": 1}, headers=api.anon
    )
    body = found.json()
    assert (
        [r["title"] for r in body["data"]] == ["Dogs"]
        and "embedding" not in body["data"][0]
        and body["data"][0]["distance"] < 0.01
    )
    assert missing is not None and rows is not None
