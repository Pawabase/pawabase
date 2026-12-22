"""Defining buckets: the five management routes, what they refuse, what they announce."""

import pytest
from storage_api.platform.ids import is_ulid

from tests.conftest import MANAGE, ServiceError


async def refusal(call):
    with pytest.raises(ServiceError) as error:
        await call
    return error.value.status


async def test_the_crud_keeps_the_old_shapes_and_tells_everyone(api):
    made = await api.studio.post(f"{MANAGE}/buckets", json={"name": "media", "public": True})
    assert is_ulid(made["id"]) and made["signed_uploads"] is True and "deleted_at" not in made
    assert await refusal(api.studio.post(f"{MANAGE}/buckets", json={"name": "media"})) == 409
    assert [b["name"] for b in (await api.studio.get(f"{MANAGE}/buckets"))["data"]] == ["media"]
    changed = await api.studio.put(f"{MANAGE}/buckets/media", json={"name": "media", "accepts": ["image/*"]})
    assert changed["accepts"] == ["image/*"] and changed["public"] is False
    seen = await api.http.get("/storage/v1/buckets", headers=api.context_headers())
    assert seen.json() == {"data": [{"name": "media", "public": False, "accepts": ["image/*"], "max_bytes": 0}]}
    await api.studio.delete(f"{MANAGE}/buckets/media")
    assert await refusal(api.studio.get(f"{MANAGE}/buckets/media")) == 404
    audited = [e["data"]["action"] for e in api.events("audit.recorded")]
    assert audited == ["buckets.created", "buckets.updated", "buckets.deleted"]
    assert api.events("buckets.created")[0]["data"] == {"name": "media"}


async def test_bad_definitions_are_refused(api):
    for body in ({"name": "Bad Name"}, {"name": "ok", "read_policy": "nobody-defined-this"}, {"name": "ok", "transforms": {"nope": 1}}):
        assert await refusal(api.studio.post(f"{MANAGE}/buckets", json=body)) == 422


async def test_named_policies_come_from_idhub(api):
    api.idhub.policies["editors"] = {"role": "editor"}
    await api.studio.post(f"{MANAGE}/buckets", json={"name": "media", "write_policy": "editors"})
    for roles, status in ((["editor"], 201), ([], 403)):
        headers = api.user_headers(roles=roles)
        assert (await api.http.put(f"/storage/v1/object/media/{status}.txt", content=b"hi", headers=headers)).status_code == status


async def test_managing_needs_a_secret_key(api):
    assert (await api.http.get(f"{MANAGE}/buckets")).status_code == 401
    assert (await api.http.get(f"{MANAGE}/buckets", headers=api.user_headers())).status_code == 401


async def test_healthz(api):
    assert (await api.http.get("/healthz")).json()["status"] == "ok"
