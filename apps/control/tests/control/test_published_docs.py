"""The published API reference: off until switched on, only the data API, the owner's options, and an optional password."""


import pytest

from control.control.apidocs import published
from tests.control.conftest import ServiceError
from tests.control.test_api_docs_data_plane import ENV, shop  # noqa: F401

REFERENCE = "/docs/v1/reference"


async def settings(api, **values):
    return await api.studio.patch(ENV, json={"settings": values})


async def test_nothing_is_published_until_it_is_switched_on(shop):  # noqa: F811
    assert (await shop.http.get(REFERENCE)).status_code == 404
    await settings(shop, public_docs=True)
    answer = await shop.http.get(REFERENCE)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["api_url"]
    assert body["sections"] == list(published.DEFAULT_SECTIONS)
    paths = body["document"]["paths"]
    assert "/rest/v1/items" in paths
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
    assert kinds == {"tables", "auth", "storage", "realtime"}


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
    await settings(shop, api_docs={"hidden": ["items"]})
    assert "/rest/v1/items" not in (await shop.http.get(REFERENCE)).json()["document"]["paths"]
    assert "/rest/v1/items" not in (await shop.http.get("/docs/v1/openapi.json")).json()["paths"]
    # A choice stored before custom routes and flows went away still reads.
    await settings(shop, api_docs={"title": "Kept", "sections": ["tables", "routes", "flows"]})
    body = (await shop.http.get(REFERENCE)).json()
    assert body["title"] == "Kept" and body["sections"] == ["tables"]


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
    assert (await shop.http.get("/docs/v1/openapi.json")).status_code == 401
    assert (await shop.http.get("/docs/v1")).status_code == 401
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
    assert answer["outline"] == {"tables": ["items"]}


async def test_studio_reads_the_whole_reference_published_or_not(shop):  # noqa: F811
    await settings(shop, api_docs={"sections": ["tables"], "hidden": ["items"], "title": "Shop API"})
    whole = await shop.studio.get(f"{ENV}/api-docs/reference")
    assert whole["published"] is False and whole["title"] == "Shop API"
    assert whole["sections"] == list(published.SECTIONS)
    paths = whole["document"]["paths"]
    assert "/rest/v1/items" in paths and "/auth/v1/token" in paths
    readers = await shop.studio.get(f"{ENV}/api-docs/reference", params={"as": "readers"})
    assert readers["sections"] == ["tables"] and "/rest/v1/items" not in readers["document"]["paths"]
    assert (await shop.http.get(REFERENCE)).status_code == 404  # still not public
    with pytest.raises(ServiceError):
        await shop.studio.get(f"{ENV}/api-docs/reference", params={"version": "latest"})


def test_options_keep_their_shape():
    from control.control.apidocs.published import clean_options

    clean = clean_options(
        {"notes": {"items": " Things. "}, "default_language": "python-sdk", "try_it": False}
    )
    assert (
        clean["notes"] == {"items": "Things."}
        and clean["default_language"] == "python-sdk"
        and clean["try_it"] is False
    )
    for bad in ({"default_language": "cobol"}, {"notes": {"x": 1}}):
        with pytest.raises(ValueError):
            clean_options(bad)
