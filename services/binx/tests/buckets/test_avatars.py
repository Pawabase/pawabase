"""The storage side of profile pictures, called exactly as kessi does (``x-pawabase-env``, ``buckets/ensure``, PUT, DELETE)."""

import pytest

from binx.buckets.models import Bucket

ENV = "/platform/v1/envs/development"
TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"]
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000001e221bc330000000049454e44ae426082"
)
MARKER = "/storage/v1/object/public/development/avatars/"


@pytest.fixture
def kessi_headers(api):
    headers = api.context_headers("development", role="service")
    return {"apikey": headers["apikey"], "x-pawabase-env": "development"}


async def ensure(api, headers, name="avatars", max_bytes=2048 * 1024):
    body = {
        "name": name,
        "description": "Profile pictures. Made for you; change it like any bucket.",
        "public": True,
        "write_policy": "service",
        "update_policy": "service",
        "delete_policy": "service",
        "accepts": TYPES,
        "max_bytes": max_bytes,
        "cache_max_age": 86400,
    }
    return await api.http.post("/storage/v1/admin/buckets/ensure", json=body, headers=headers)


async def upload(api, headers, key, data=PNG, bucket="avatars", kind="image/png"):
    return await api.http.put(f"/storage/v1/object/{bucket}/{key}", content=data, headers={**headers, "content-type": kind})


async def test_the_first_picture_makes_a_public_bucket_and_anyone_can_see_it(api, kessi_headers):
    assert (await ensure(api, kessi_headers)).status_code == 201
    assert (await ensure(api, kessi_headers)).status_code == 200
    bucket = await api.db(lambda: Bucket.get(env="development", name="avatars"))
    assert bucket.public is True and "image/png" in bucket.accepts and bucket.cache_max_age == 86400

    done = await upload(api, kessi_headers, "u1/a.png")
    url = done.json()["url"]
    assert done.status_code == 201 and url == f"http://gateway.test{MARKER}u1/a.png"
    for path in (url.removeprefix("http://gateway.test"), "/storage/v1/files/development/avatars/u1/a.png"):
        served = await api.http.get(path)
        assert served.status_code == 200 and served.content == PNG
        assert served.headers["cache-control"] == "public, max-age=86400"
    assert (await api.http.head(f"{MARKER}u1/a.png")).headers["content-length"] == str(len(PNG))


async def test_an_old_picture_can_be_removed_by_the_key_in_its_url(api, kessi_headers):
    await ensure(api, kessi_headers)
    url = (await upload(api, kessi_headers, "u1/a.png")).json()["url"]
    gone = await api.http.delete(f"/storage/v1/object/avatars/{url.split(MARKER, 1)[1]}", headers=kessi_headers)
    assert gone.status_code == 204
    assert (await api.http.get(f"{MARKER}u1/a.png")).status_code == 404


async def test_only_images_within_the_size_limit_are_taken(api, kessi_headers):
    await ensure(api, kessi_headers, max_bytes=16 * 1024)
    fake = await upload(api, kessi_headers, "u1/a.png", b"<html>not a picture</html>" * 20)
    assert fake.status_code in (400, 415, 422), fake.text
    assert (await upload(api, kessi_headers, "u1/b.png", PNG + b"\0" * (17 * 1024))).status_code in (400, 413)


async def test_an_app_cannot_write_to_the_bucket_or_make_one(api, kessi_headers):
    await ensure(api, kessi_headers)
    person = api.user_headers("development", user_id="7")
    assert (await upload(api, person, "someone-else/pic.png")).status_code in (401, 403)
    assert (await ensure(api, person, name="mine")).status_code == 401


async def test_the_bucket_is_theirs_to_change(api, kessi_headers):
    body = {"name": "profile-pics", "public": True, "write_policy": "service", "accepts": ["image/png"]}
    await api.studio.post(f"{ENV}/buckets", json=body)
    assert (await ensure(api, kessi_headers, name="profile-pics")).json()["accepts"] == ["image/png"]  # left as it is
    await api.studio.put(f"{ENV}/buckets/profile-pics", json={**body, "write_policy": "authenticated"})
    done = await upload(api, kessi_headers, "u1/a.png", bucket="profile-pics")
    assert done.status_code == 201 and "/profile-pics/" in done.json()["url"]
    assert not await api.db(lambda: Bucket.filter(name="avatars").exists())


async def test_a_bucket_called_public_keeps_its_old_paths(api):
    await api.studio.post(f"{ENV}/buckets", json={"name": "public", "write_policy": "authenticated"})
    person = api.user_headers("development", user_id="7")
    assert (await upload(api, person, "development/avatars/a.png", bucket="public")).status_code == 201
    got = await api.http.get("/storage/v1/object/public/development/avatars/a.png", headers=person)
    assert got.status_code == 200 and got.content == PNG
    assert (await api.http.delete("/storage/v1/object/public/development/avatars/a.png", headers=person)).status_code == 204
