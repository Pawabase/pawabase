"""Signed URLs stay behind binx: policies, sniffing and limits apply to them too. Wildcards in ``accepts``."""

import pytest

from binx.store.manager import MimePatterns
from tests.conftest import ServiceError

ENV = "/platform/v1/envs/development"


async def test_storage_with_policies_and_signed_urls(api):
    await api.studio.post(
        f"{ENV}/buckets",
        json={
            "name": "avatars",
            "read_policy": "public",
            "write_policy": {"eq": ["$object.segments.0", "$auth.user_id"]},
            "accepts": ["image/png"],
            "signed_downloads": True,
        },
    )
    ada = api.user_headers("development", user_id="7")
    anon = api.context_headers("development")
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    assert (
        await api.http.put(
            "/storage/v1/object/avatars/8/me.png",
            content=png,
            headers={**ada, "content-type": "image/png"},
        )
    ).status_code == 403
    uploaded = await api.http.put(
        "/storage/v1/object/avatars/7/me.png",
        content=png,
        headers={**ada, "content-type": "image/png"},
    )
    assert uploaded.status_code == 201 and uploaded.json()["content_type"] == "image/png"
    html = await api.http.put(
        "/storage/v1/object/avatars/7/evil.png",
        content=b"<html><script>alert(1)</script>",
        headers={**ada, "content-type": "image/png"},
    )
    assert html.status_code == 400  # sniffed as HTML, refused by the bucket's accepts
    download = await api.http.get("/storage/v1/object/avatars/7/me.png", headers=anon)
    assert (
        download.status_code == 200
        and download.content == png
        and download.headers["x-content-type-options"] == "nosniff"
    )
    signed = (
        await api.http.post(
            "/storage/v1/sign/avatars/7/me.png", json={"method": "GET"}, headers=ada
        )
    ).json()
    path = signed["url"].replace(api.settings.public_url, "")
    fetched = await api.http.get(path)
    assert fetched.status_code == 200 and fetched.content == png
    assert (await api.http.get(path.replace("token=", "token=x"))).status_code == 404
    listing = (await api.studio.get(f"{ENV}/buckets/avatars/objects?prefix=7/"))["files"]
    assert [f["key"] for f in listing] == ["7/me.png"]
    uploads = api.events("file.uploaded")
    assert uploads[0]["data"]["key"] == "7/me.png" and uploads[0]["env"] == "development"


async def test_signed_storage_stays_behind_pawabase_and_enforces_bucket_rules(api):
    body = {
        "name": "audio",
        "public": False,
        "read_policy": "authenticated",
        "write_policy": "authenticated",
        "accepts": ["audio/*"],
        "max_bytes": 1024,
        "signed_uploads": False,
        "signed_downloads": False,
    }
    await api.studio.post(f"{ENV}/buckets", json=body)
    ada = api.user_headers("development", user_id="7")

    # Disabled means disabled for both application callers and Studio, with a useful status instead of a 500.
    assert (
        await api.http.post("/storage/v1/sign/audio/song.mp3", json={"method": "PUT"}, headers=ada)
    ).status_code == 403
    with pytest.raises(ServiceError) as refused:
        await api.studio.post(
            f"{ENV}/buckets/audio/sign",
            json={"key": "song.mp3", "method": "PUT"},
        )
    assert refused.value.status == 403

    body.update({"signed_uploads": True, "signed_downloads": True})
    await api.studio.put(f"{ENV}/buckets/audio", json=body)

    grant = await api.studio.post(
        f"{ENV}/buckets/audio/sign",
        json={
            "key": "song.mp3",
            "method": "PUT",
            "content_type": "audio/mpeg",
            "max_bytes": 512,
        },
    )
    assert grant["url"].startswith(f"{api.settings.public_url}/storage/v1/signed/")
    path = grant["url"].replace(api.settings.public_url, "")

    # A DOCX/ZIP body cannot become audio merely by claiming audio/mpeg.
    disguised = await api.http.put(
        path,
        content=b"PK\x03\x04" + b"\x00" * 64,
        headers={"content-type": "audio/mpeg"},
    )
    assert disguised.status_code == 400

    uploaded = await api.http.put(
        path,
        content=b"ID3" + b"\x00" * 64,
        headers={"content-type": "audio/mpeg"},
    )
    assert uploaded.status_code == 201

    read = await api.studio.post(
        f"{ENV}/buckets/audio/sign",
        json={"key": "song.mp3", "method": "GET", "expires_in": 3600},
    )
    assert read["url"].startswith(f"{api.settings.public_url}/storage/v1/signed/")
    read_path = read["url"].replace(api.settings.public_url, "")
    assert (await api.http.get(read_path)).status_code == 200

    # Turning signed downloads off revokes even a previously issued bearer link immediately.
    body["signed_downloads"] = False
    await api.studio.put(f"{ENV}/buckets/audio", json=body)
    assert (await api.http.get(read_path)).status_code == 404


async def test_bucket_accepts_wildcard_mime_patterns(api):
    # Regression: "image/*" was compared to "image/png" by equality, so a
    # wildcard bucket refused every upload with a 400.
    await api.studio.post(
        f"{ENV}/buckets",
        json={
            "name": "photos",
            "write_policy": "authenticated",
            "accepts": ["image/*", "application/pdf"],
        },
    )
    ada = api.user_headers("development", user_id="7")
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    raw = await api.http.put(
        "/storage/v1/object/photos/a.png", content=png, headers={**ada, "content-type": "image/png"}
    )
    assert raw.status_code == 201, raw.text
    multipart = await api.http.post(
        "/storage/v1/object/photos/b.png", files={"file": ("b.png", png, "image/png")}, headers=ada
    )
    assert multipart.status_code == 201, multipart.text
    disguised = await api.http.put(
        "/storage/v1/object/photos/evil.png",
        content=b"<html><script>alert(1)</script>",
        headers={**ada, "content-type": "image/png"},
    )
    assert disguised.status_code == 400  # still sniffed, still refused


def test_mime_patterns():
    patterns = MimePatterns(["image/*", "Application/PDF"])
    assert "image/png" in patterns and "image/webp" in patterns
    assert "application/pdf; charset=binary" in patterns
    assert "text/html" not in patterns and "imagex/png" not in patterns
    assert "text/csv" in MimePatterns(["*/*"])
    assert ", ".join(patterns) == "image/*, application/pdf"
