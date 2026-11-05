"""Profile pictures: a person's avatar is an object in a public bucket, and ``avatar_url`` points at it.

The bucket is named by the directory's ``avatars.bucket`` (``avatars`` by default). If the environment has no bucket of that name, one is
made the first time a picture is uploaded: public to read, images only, writable only by the server (its write policy is ``service``, which the server's own credential always satisfies), so an application
cannot put arbitrary files there and a person can only change their own picture through the avatar routes. The bucket is an ordinary bucket
definition afterwards: rename it, change its size limit or its image types, or point ``avatars.bucket`` at a bucket of your own.
"""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator
from typing import Any

from sillo.storage import PolicyRefused, StorageError, UnsafeKey

from pawabase_server.db.models import AuthUser, Bucket, Environment
from pawabase_server.environments.state import bump
from pawabase_server.projects import quotas

#: The image types an avatar may be, and the file extension each gets.
IMAGE_TYPES = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
    "image/gif": "gif",
}
#: The credential a server-side write presents: the bucket's writes answer to ``service``.
SERVER = {"is_service": True, "role": "service", "scopes": []}


class AvatarError(Exception):
    """A picture the directory will not take, with the HTTP status that describes why."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def settings(config: Any) -> dict[str, Any]:
    return config.policy("avatars")


async def ensure_bucket(platform: Any, env: str, name: str, max_bytes: int) -> Any:
    """The environment's state with a bucket called *name* in it, making the bucket when it is missing."""
    state = await platform.state(env)
    if name in state.buckets:
        return state
    environment = await Environment.get(name=env)
    try:
        await quotas.check_count(state, "max_buckets")
    except Exception as error:  # the plan's bucket limit
        raise AvatarError(
            409, f"there is no {name!r} bucket and no room to make one: {error}"
        ) from error
    await Bucket.get_or_create(
        environment=environment,
        name=name,
        defaults={
            "description": "Profile pictures. Made for you; change it like any bucket.",
            "public": True,
            "write_policy": "service",
            "update_policy": "service",
            "delete_policy": "service",
            "accepts": list(IMAGE_TYPES),
            "max_bytes": max_bytes,
            "cache_max_age": 86400,
        },
    )
    await bump(environment.id)
    state = await platform.state(env)
    if name not in state.buckets:
        raise AvatarError(503, f"the {name!r} bucket was made but is not loaded yet; try again")
    return state


def _own_key(platform: Any, state: Any, bucket: str, url: str | None) -> str | None:
    """The key *url* names when it is an object of *bucket* on this gateway, else ``None`` (a picture from elsewhere is not ours to delete)."""
    if not url:
        return None
    prefix = platform.storage.object_url(state, bucket, "")
    return url[len(prefix) :] if url.startswith(prefix) and len(url) > len(prefix) else None


async def _drop(platform: Any, state: Any, bucket: str, key: str | None) -> None:
    if not key:
        return
    try:
        await platform.storage.bucket(state, bucket, credential=SERVER).delete(key)
    except (
        PolicyRefused,
        StorageError,
        UnsafeKey,
    ):  # an old picture that cannot be removed is not worth failing the new one for
        return


async def store(
    platform: Any,
    config: Any,
    user: AuthUser,
    body: AsyncIterator[bytes],
    content_type: str,
) -> str:
    """Save *body* as *user*'s picture, point ``avatar_url`` at it and forget the previous one. Returns the URL."""
    rules = settings(config)
    if not rules["enabled"]:
        raise AvatarError(403, "profile pictures are switched off for this environment")
    kind = (content_type or "").split(";")[0].strip().lower()
    if kind not in IMAGE_TYPES:
        raise AvatarError(415, "a picture must be a PNG, JPEG, WebP or GIF image")
    bucket = rules["bucket"]
    state = await ensure_bucket(platform, user.env, bucket, rules["max_kb"] * 1024)
    key = f"{user.id}/{secrets.token_hex(8)}.{IMAGE_TYPES[kind]}"
    limit = rules["max_kb"] * 1024

    async def capped() -> AsyncIterator[bytes]:
        total = 0
        async for chunk in body:
            total += len(chunk)
            if total > limit:
                raise AvatarError(413, f"a picture can be at most {rules['max_kb']} KB")
            yield chunk

    previous = _own_key(platform, state, bucket, user.avatar_url)
    try:
        await platform.storage.bucket(state, bucket, credential=SERVER).put(
            key, capped(), content_type=kind
        )
    except PolicyRefused as error:
        raise AvatarError(403, f"the {bucket!r} bucket refused the picture") from error
    except (UnsafeKey, StorageError) as error:
        raise AvatarError(422, str(error)) from error
    user.avatar_url = platform.storage.object_url(state, bucket, key)
    await user.save()
    await _drop(platform, state, bucket, previous)
    return user.avatar_url


async def remove(platform: Any, config: Any, user: AuthUser) -> None:
    """Clear *user*'s picture, deleting the object when it is one of ours."""
    bucket = settings(config)["bucket"]
    state = await platform.state(user.env)
    previous = (
        _own_key(platform, state, bucket, user.avatar_url) if bucket in state.buckets else None
    )
    user.avatar_url = None
    await user.save()
    await _drop(platform, state, bucket, previous)
