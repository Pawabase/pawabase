"""Profile pictures: an object in a public bucket that ``avatar_url`` points at.

kessi checks the picture (type, size, the directory's rules); binx stores it. The bucket is the directory's ``avatars.bucket``
(``avatars`` by default) and binx makes it on first use: public to read, images only, writable only with a secret key, so a person can
change their own picture only through these routes. Contract with binx (secret key, ``x-pawabase-env``)::

    POST   /storage/v1/admin/buckets/ensure    {name, public, write_policy, update_policy, delete_policy, accepts, max_bytes, cache_max_age}
    PUT    /storage/v1/object/{bucket}/{key}   raw body, content-type          -> {"url": public URL}
    DELETE /storage/v1/object/{bucket}/{key}
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from typing import Any

import httpx

from kessi.container import Kessi
from kessi.control.environments.config import AuthConfig
from kessi.identity.accounts.models import User

IMAGE_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif"}


class AvatarError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _client(k: Kessi) -> httpx.AsyncClient:
    if not k.settings.storage_url:
        raise AvatarError(503, "storage is not connected to this instance")
    return k.http(base_url=k.settings.storage_url.rstrip("/"), timeout=30)


def _headers(k: Kessi, env: str, **extra: str) -> dict[str, str]:
    return {"apikey": k.settings.storage_key, "x-pawabase-env": env, **extra}


def _own_key(k: Kessi, env: str, bucket: str, url: str | None) -> str | None:
    """The key *url* names when it is one of our pictures, else ``None`` (a picture from elsewhere is not ours to delete)."""
    marker = f"/storage/v1/object/public/{env}/{bucket}/"
    if not url or marker not in url:
        return None
    return url.split(marker, 1)[1] or None


async def _ensure_bucket(k: Kessi, client: httpx.AsyncClient, env: str, name: str, max_bytes: int) -> None:
    body = {
        "name": name,
        "description": "Profile pictures. Made for you; change it like any bucket.",
        "public": True,
        "write_policy": "service",
        "update_policy": "service",
        "delete_policy": "service",
        "accepts": list(IMAGE_TYPES),
        "max_bytes": max_bytes,
        "cache_max_age": 86400,
    }
    reply = await client.post("/storage/v1/admin/buckets/ensure", json=body, headers=_headers(k, env))
    if reply.status_code >= 400:
        raise AvatarError(409, f"there is no {name!r} bucket and it could not be made: {reply.text[:200]}")


async def _drop(k: Kessi, client: httpx.AsyncClient, env: str, bucket: str, key: str | None) -> None:
    if key:
        try:
            await client.delete(f"/storage/v1/object/{bucket}/{key}", headers=_headers(k, env))
        except httpx.HTTPError:
            return  # an old picture that cannot be removed is not worth failing the new one for


async def store(k: Kessi, config: AuthConfig, user: User, body: AsyncIterator[bytes], content_type: str) -> str:
    rules = config.policy("avatars")
    if not rules["enabled"]:
        raise AvatarError(403, "profile pictures are switched off for this environment")
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind not in IMAGE_TYPES:
        raise AvatarError(415, "a picture must be a PNG, JPEG, WebP or GIF image")
    limit = rules["max_kb"] * 1024
    data = bytearray()
    async for chunk in body:
        data += chunk
        if len(data) > limit:
            raise AvatarError(413, f"a picture can be at most {rules['max_kb']} KB")
    bucket = rules["bucket"]
    key = f"{user.id}/{secrets.token_hex(8)}.{IMAGE_TYPES[kind]}"
    previous = _own_key(k, user.env, bucket, user.avatar_url)
    async with _client(k) as client:
        await _ensure_bucket(k, client, user.env, bucket, limit)
        try:
            reply = await client.put(f"/storage/v1/object/{bucket}/{key}", content=bytes(data), headers=_headers(k, user.env, **{"content-type": kind}))
        except httpx.HTTPError as error:
            raise AvatarError(503, "storage could not be reached") from error
        if reply.status_code == 403:
            raise AvatarError(403, f"the {bucket!r} bucket refused the picture")
        if reply.status_code >= 400:
            raise AvatarError(422, reply.text[:200])
        user.avatar_url = str(reply.json().get("url") or "")
        await user.save(update_fields=["avatar_url", "updated_at"])
        await _drop(k, client, user.env, bucket, previous)
    return user.avatar_url


async def remove(k: Kessi, config: AuthConfig, user: User) -> None:
    bucket = config.policy("avatars")["bucket"]
    previous = _own_key(k, user.env, bucket, user.avatar_url)
    user.avatar_url = None
    await user.save(update_fields=["avatar_url", "updated_at"])
    if previous and k.settings.storage_url:
        async with _client(k) as client:
            await _drop(k, client, user.env, bucket, previous)


def describe(config: AuthConfig) -> dict[str, Any]:
    rules = config.policy("avatars")
    return {"enabled": rules["enabled"], "bucket": rules["bucket"], "max_kb": rules["max_kb"], "types": list(IMAGE_TYPES)}
