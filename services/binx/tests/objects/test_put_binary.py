"""What hustl's ``storage.put`` block needs of binx: an image stored with a secret key, served publicly, under the bucket's rules.

Decoding base64 and data URLs is the block's own work and is tested in hustl.
"""

import pytest

ENV = "/platform/v1/envs/development"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture
async def media(api):
    body = {"name": "media", "public": True, "read_policy": "public", "write_policy": "service", "accepts": ["image/*"]}
    await api.studio.post(f"{ENV}/buckets", json=body)
    return api


async def put(api, key, data):
    headers = {**api.context_headers("development", role="service"), "content-type": "image/png"}
    return await api.http.put(f"/storage/v1/object/media/{key}", content=data, headers=headers)


async def test_an_image_is_stored_as_what_it_is_and_served_publicly(media):
    done = await put(media, "logos/shop.png", PNG)
    assert done.status_code == 201, done.text
    out = done.json()
    assert out["key"] == "logos/shop.png" and out["size"] == len(PNG) and out["content_type"] == "image/png"
    assert out["url"].endswith("/storage/v1/files/development/media/logos/shop.png")
    served = await media.http.get("/storage/v1/files/development/media/logos/shop.png")
    assert served.status_code == 200 and served.content == PNG


async def test_the_bucket_still_refuses_what_it_does_not_accept(media):
    assert (await put(media, "evil.png", b"<html><script>alert(1)</script>")).status_code == 400
