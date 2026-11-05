"""Profile pictures: stored in a public bucket that is made on first use, and that people can reshape."""

import pytest

from pawabase_server.db.models import Bucket

ENV = "/platform/v1/envs/development"
PASSWORD = "correct-horse-battery-staple"
# A 1x1 transparent PNG.
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000001e221bc330000000049454e44ae426082"
)


@pytest.fixture
async def person(api):
    anon = api.context_headers("development")
    signup = await api.http.post(
        "/auth/v1/signup", json={"email": "ada@example.com", "password": PASSWORD}, headers=anon
    )
    assert signup.status_code == 201, signup.text
    return {**anon, "Authorization": f"Bearer {signup.json()['access_token']}"}


async def configure(api, **avatars):
    """Change the avatar settings, and drop the 10-second auth-config cache so the next request sees them."""
    await api.studio.patch(ENV, json={"auth": {"directory": {"avatars": avatars}}})
    await api.platform.cache.delete("authcfg:development")


async def upload(api, headers, data=PNG, kind="image/png"):
    return await api.http.put(
        "/auth/v1/user/avatar", content=data, headers={**headers, "content-type": kind}
    )


async def test_the_first_picture_makes_a_public_avatars_bucket(api, person):
    assert (
        await api.http.get("/storage/v1/buckets", headers=api.studio.headers())
    ).status_code in (200, 401, 403)
    assert not await Bucket.filter(name="avatars").exists()

    done = await upload(api, person)
    assert done.status_code == 200, done.text
    url = done.json()["avatar_url"]
    assert "/storage/v1/files/development/avatars/" in url and url.endswith(".png")

    bucket = await Bucket.get(name="avatars")
    assert bucket.public is True and "image/png" in bucket.accepts

    # Anyone can see the picture, with no key at all.
    path = (
        url.split("gateway.test", 1)[-1] if "gateway.test" in url else url[url.index("/storage") :]
    )
    served = await api.http.get(path)
    assert served.status_code == 200 and served.content == PNG
    assert (await api.http.get("/auth/v1/user", headers=person)).json()["avatar_url"] == url


async def test_a_new_picture_replaces_and_removes_the_old_one(api, person):
    first = (await upload(api, person)).json()["avatar_url"]
    second = (await upload(api, person)).json()["avatar_url"]
    assert first != second

    def path(url):
        return url[url.index("/storage") :]

    assert (await api.http.get(path(first))).status_code == 404
    assert (await api.http.get(path(second))).status_code == 200

    gone = await api.http.delete("/auth/v1/user/avatar", headers=person)
    assert gone.status_code == 200 and gone.json()["avatar_url"] is None
    assert (await api.http.get(path(second))).status_code == 404


async def test_only_images_within_the_size_limit_are_taken(api, person):
    text = await upload(api, person, b"hello", "text/plain")
    assert text.status_code == 415
    fake = await upload(api, person, b"<html>not a picture</html>" * 20, "image/png")
    assert fake.status_code in (400, 415, 422), (
        fake.text
    )  # the bucket sniffs what the file really is

    await configure(api, max_kb=16)
    big = await upload(api, person, PNG + b"\0" * (17 * 1024))
    assert big.status_code == 413


async def test_an_app_cannot_write_to_the_avatars_bucket_directly(api, person):
    await upload(api, person)
    direct = await api.http.put(
        "/storage/v1/object/avatars/someone-else/pic.png",
        content=PNG,
        headers={**person, "content-type": "image/png"},
    )
    assert direct.status_code in (401, 403)


async def test_the_bucket_is_theirs_to_change(api, person):
    # Pointing the setting at a bucket of their own: it is used as it is, and nothing else is made.
    await api.studio.post(
        f"{ENV}/buckets",
        json={
            "name": "profile-pics",
            "public": True,
            "write_policy": "service",
            "update_policy": "service",
            "delete_policy": "service",
            "accepts": ["image/png"],
        },
    )
    await configure(api, bucket="profile-pics")
    done = await upload(api, person)
    assert done.status_code == 200, done.text
    assert "/profile-pics/" in done.json()["avatar_url"]
    assert not await Bucket.filter(name="avatars").exists()

    # Loosening the bucket's write policy does not break pictures: the server writes with its own credential.
    await api.studio.put(
        f"{ENV}/buckets/profile-pics",
        json={
            "name": "profile-pics",
            "public": True,
            "write_policy": "authenticated",
            "accepts": ["image/png"],
        },
    )
    assert (await upload(api, person)).status_code == 200


async def test_pictures_can_be_switched_off(api, person):
    await configure(api, enabled=False)
    off = await upload(api, person)
    assert off.status_code == 403 and "switched off" in off.text
    assert not await Bucket.filter(name="avatars").exists()


async def test_an_administrator_can_set_and_clear_a_picture(api, person):
    user = (await api.http.get("/auth/v1/user", headers=person)).json()
    base = f"/admin/v1/envs/development/users/{user['id']}/avatar"
    set_ = await api.http.put(
        base, content=PNG, headers={**api.studio.headers(), "content-type": "image/png"}
    )
    assert set_.status_code == 200, set_.text
    assert set_.json()["avatar_url"].endswith(".png")
    cleared = await api.http.delete(base, headers=api.studio.headers())
    assert cleared.status_code == 200 and cleared.json()["avatar_url"] is None


def test_the_directory_checks_the_avatar_settings():
    from pawabase_server.identity import directory

    assert directory.section({}, "avatars") == {
        "enabled": True,
        "bucket": "avatars",
        "max_kb": 2048,
    }
    with pytest.raises(ValueError, match="bucket name"):
        directory.clean({"avatars": {"bucket": "Not A Bucket"}}, strict=True)
    with pytest.raises(ValueError, match="whole number"):
        directory.clean({"avatars": {"max_kb": 0}}, strict=True)
