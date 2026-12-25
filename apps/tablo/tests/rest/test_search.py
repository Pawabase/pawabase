"""Full-text search on generated list routes, and the SQL it compiles to."""

import pytest
from pypika_tortoise import MySQLQuery, PostgreSQLQuery, SQLLiteQuery
from tablo.engine.store import ResourceSpec, ResourceStore

from tests.conftest import ServiceError

ENV = "/rest/v1/manage"

POSTS = {
    "name": "posts",
    "fields": [
        {"name": "title", "type": "string", "required": True},
        {"name": "body", "type": "text"},
        {"name": "status", "type": "string", "enum": ["draft", "live"], "default": "draft"},
        {"name": "views", "type": "integer", "default": 0},
    ],
    "operations": {
        "list": {
            "enabled": True,
            "policy": {"eq": ["$record.status", "live"]},
            "search": {"fields": ["title", "body"]},
        },
        "create": {"enabled": True, "policy": "authenticated"},
    },
}

NOTES = {
    "name": "notes",
    "fields": [{"name": "text", "type": "string"}],
    "operations": {"list": {"enabled": True, "policy": "public"}},
}


@pytest.fixture
async def blog(api):
    for resource in (POSTS, NOTES):
        await api.studio.post(f"{ENV}/resources", json=resource)
        await api.studio.post(f"{ENV}/resources/{resource['name']}/migrate")
    ada = api.user_headers(user_id="1")
    posts = [
        {"title": "Launching Pawabase", "body": "The complete backend.", "status": "live"},
        {"title": "Search deep dive", "body": "Full-text search, explained.", "status": "live"},
        {"title": "Draft: search roadmap", "body": "Secret plans.", "status": "draft"},
        {"title": "Cooking pasta", "body": "A 100% reliable recipe.", "status": "live"},
    ]
    for post in posts:
        created = await api.http.post("/rest/v1/posts", json=post, headers=ada)
        assert created.status_code == 201, created.text
    return api


async def test_search_matches_title_and_body_case_insensitively(blog):
    anon = blog.context_headers()
    by_title = (await blog.http.get("/rest/v1/posts?q=pawabase", headers=anon)).json()
    assert [p["title"] for p in by_title["data"]] == ["Launching Pawabase"]
    by_body = (await blog.http.get("/rest/v1/posts?q=EXPLAINED", headers=anon)).json()
    assert [p["title"] for p in by_body["data"]] == ["Search deep dive"]


async def test_search_respects_read_policies(blog):
    anon = blog.context_headers()
    # "search" appears in two posts, but the draft is invisible to anon.
    result = (await blog.http.get("/rest/v1/posts?q=search", headers=anon)).json()
    assert [p["title"] for p in result["data"]] == ["Search deep dive"]
    assert result["total"] == 1
    # A service key bypasses the read policy and finds the draft too.
    service = blog.context_headers(role="service")
    everything = (await blog.http.get("/rest/v1/posts?q=search", headers=service)).json()
    assert everything["total"] == 2


async def test_search_terms_phrases_filters_and_sort(blog):
    anon = blog.context_headers()
    # Every term must match somewhere: title or body.
    both = (await blog.http.get("/rest/v1/posts?q=search+explained", headers=anon)).json()
    assert [p["title"] for p in both["data"]] == ["Search deep dive"]
    none = (await blog.http.get("/rest/v1/posts?q=search+pasta", headers=anon)).json()
    assert none["data"] == []
    phrase = (await blog.http.get('/rest/v1/posts?q="deep dive"', headers=anon)).json()
    assert [p["title"] for p in phrase["data"]] == ["Search deep dive"]
    # Wildcards in the query are literal characters, not patterns.
    literal = (await blog.http.get("/rest/v1/posts?q=100%25", headers=anon)).json()
    assert [p["title"] for p in literal["data"]] == ["Cooking pasta"]
    # Search composes with ordinary filters and sorting.
    filtered = (
        await blog.http.get("/rest/v1/posts?q=search&filter[title]=like.Search*", headers=anon)
    ).json()
    assert [p["title"] for p in filtered["data"]] == ["Search deep dive"]
    blank = (await blog.http.get("/rest/v1/posts?q=+", headers=anon)).json()
    assert blank["total"] == 3  # a blank query lists, it does not search


async def test_search_not_enabled_is_a_client_error(blog):
    anon = blog.context_headers()
    refused = await blog.http.get("/rest/v1/notes?q=anything", headers=anon)
    assert refused.status_code == 400
    assert "does not support search" in refused.text
    plain = (await blog.http.get("/rest/v1/notes", headers=anon)).json()
    assert plain["data"] == []


async def test_search_definition_validation(api):
    invalid = [
        ({"search": {"fields": ["nope"]}}, "unknown field"),
        ({"search": {"fields": ["views"]}}, "non-text"),
        ({"search": {"fields": []}}, ""),
    ]
    for search, message in invalid:
        body = {**POSTS, "operations": {"list": {**POSTS["operations"]["list"], **search}}}
        with pytest.raises(ServiceError) as refused:
            await api.studio.post(f"{ENV}/resources", json=body)
        assert refused.value.status == 422
        assert message in str(refused.value)
    misplaced = {
        **POSTS,
        "operations": {
            "list": POSTS["operations"]["list"],
            "get": {"enabled": True, "policy": "public", "search": {"fields": ["title"]}},
        },
    }
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(f"{ENV}/resources", json=misplaced)
    assert refused.value.status == 422 and "list-operation" in str(refused.value)
    await api.studio.post(f"{ENV}/resources", json=POSTS)
    stored = await api.studio.get(f"{ENV}/resources/posts")
    assert stored["operations"]["list"]["search"] == {"fields": ["title", "body"]}


# ── the SQL other dialects get, without needing those databases ──────────────


class FakeSource:
    def __init__(self, dialect: str) -> None:
        self.dialect = dialect
        self.query_class = {
            "postgres": PostgreSQLQuery,
            "sqlite": SQLLiteQuery,
            "mysql": MySQLQuery,
        }[dialect]
        self.calls: list[tuple[str, list]] = []

    async def fetch(self, sql, params=None):
        self.calls.append((sql, list(params or [])))
        if "COUNT" in sql.upper():
            return [{"total": 7}]
        return [{}]  # a full page (limit=1) forces the count query too


def store_for(dialect: str) -> ResourceStore:
    spec = ResourceSpec(
        name="posts",
        table="posts",
        id_type="ulid",
        fields=[{"name": "title", "type": "string"}, {"name": "body", "type": "text"}],
    )
    return ResourceStore(FakeSource(dialect), spec)


async def test_postgres_gets_full_text_search_with_relevance_ranking():
    store = store_for("postgres")
    await store.list(search="hello world", search_fields=["title", "body"], limit=1)
    sql, params = store.source.calls[0]
    assert "to_tsvector" in sql and "websearch_to_tsquery" in sql
    assert "@@" in sql and "concat" in sql
    assert "ORDER BY ts_rank" in sql and 'DESC,"id" ASC' in sql
    assert "hello world" in params
    # The count query applies the same match, so totals stay correct.
    count_sql, count_params = store.source.calls[1]
    assert "@@" in count_sql and "hello world" in count_params


async def test_postgres_explicit_sort_overrides_relevance():
    store = store_for("postgres")
    await store.list(search="hello", search_fields=["title"], sort=[("title", False)], limit=1)
    sql, _ = store.source.calls[0]
    assert "ts_rank" not in sql and 'ORDER BY "title" ASC' in sql


@pytest.mark.parametrize("dialect", ["sqlite", "mysql"])
async def test_other_dialects_get_escaped_substring_matching(dialect):
    store = store_for(dialect)
    await store.list(search='100% "deep dive"', search_fields=["title", "body"], limit=1)
    sql, params = store.source.calls[0]
    assert "LOWER(" in sql and " LIKE " in sql and "ESCAPE '!'" in sql
    assert "to_tsvector" not in sql
    assert params[:2] == ["%100!%%", "%100!%%"]  # each term, once per field
    assert params[2:4] == ["%deep dive%", "%deep dive%"]
    count_sql, _ = store.source.calls[1]
    assert " LIKE " in count_sql


async def test_search_field_validation_at_the_store():
    from tablo.engine.sql import SqlError

    store = store_for("sqlite")
    with pytest.raises(SqlError):
        await store.list(search="x", search_fields=[])
    with pytest.raises(SqlError):
        await store.list(search="x", search_fields=["missing"])
    with pytest.raises(SqlError):
        await store.list(search="x" * 201, search_fields=["title"])
    with pytest.raises(SqlError):
        await store.list(search=" ".join(["word"] * 11), search_fields=["title"])


async def test_studio_table_browser_searches_with_service_rights(blog):
    # Studio's table browser searches through the management rows endpoint.
    result = await blog.studio.get(f"{ENV}/database/tables/posts/rows", params={"q": "search"})
    assert result["total"] == 2  # drafts included: Studio acts with service rights
    assert {row["title"] for row in result["data"]} == {"Search deep dive", "Draft: search roadmap"}
    combined = await blog.studio.get(
        f"{ENV}/database/tables/posts/rows",
        params={
            "q": "search",
            "filter_column": "status",
            "filter_op": "eq",
            "filter_value": "live",
        },
    )
    assert [row["title"] for row in combined["data"]] == ["Search deep dive"]
    with pytest.raises(ServiceError) as refused:
        await blog.studio.get(f"{ENV}/database/tables/notes/rows", params={"q": "x"})
    assert refused.value.status == 400


PEOPLE = {
    "name": "people",
    "fields": [
        {"name": "name", "type": "string", "required": True},
        {"name": "bio", "type": "text"},
    ],
    "operations": {
        "list": {"enabled": True, "policy": "public", "search": {"fields": ["name"]}},
        "create": {"enabled": True, "policy": "authenticated"},
    },
}


async def test_searching_a_name_column(api):
    await api.studio.post(f"{ENV}/resources", json=PEOPLE)
    await api.studio.post(f"{ENV}/resources/people/migrate")
    ada = api.user_headers(user_id="1")
    for name in ("Ada Lovelace", "Grace Hopper"):
        created = await api.http.post("/rest/v1/people", json={"name": name}, headers=ada)
        assert created.status_code == 201, created.text
    anon = api.context_headers()
    exact = (await api.http.get("/rest/v1/people?q=ada", headers=anon)).json()
    assert [row["name"] for row in exact["data"]] == ["Ada Lovelace"]
    quoted = (await api.http.get('/rest/v1/people?q="ada+lovelace"', headers=anon)).json()
    assert [row["name"] for row in quoted["data"]] == ["Ada Lovelace"]
    # The Studio browser endpoint finds the same row.
    studio = await api.studio.get(f"{ENV}/database/tables/people/rows", params={"q": "ada"})
    assert [row["name"] for row in studio["data"]] == ["Ada Lovelace"]


async def test_list_is_paginated_unless_asked_not_to(blog):
    anon = blog.context_headers()
    paged = (await blog.http.get("/rest/v1/posts?per_page=2&count=true", headers=anon)).json()
    assert (
        len(paged["data"]) == 2
        and paged["page"] == 1
        and paged["per_page"] == 2
        and paged["total"] == 3
    )

    whole = (await blog.http.get("/rest/v1/posts?paginate=false", headers=anon)).json()
    assert len(whole["data"]) == 3 and whole["page"] is None and whole["per_page"] is None
    assert whole["total"] == 3

    narrowed = (await blog.http.get("/rest/v1/posts?paginate=false&q=search", headers=anon)).json()
    assert [p["title"] for p in narrowed["data"]] == ["Search deep dive"]


async def test_the_total_is_counted_when_asked_and_free_on_the_last_page(blog):
    anon = blog.context_headers()

    async def total(query: str):
        return (await blog.http.get(f"/rest/v1/posts?{query}", headers=anon)).json()["total"]

    assert await total("per_page=2") is None and await total("per_page=2&count=true") == 3
    assert await total("per_page=2&page=2") == 3  # one record on it: the end
    assert await total("per_page=2&page=9") is None and await total("per_page=2&page=9&count=true") == 3
