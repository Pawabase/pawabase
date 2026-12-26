"""``cache``: a little memory the project's functions share."""

from __future__ import annotations

import json
from typing import Any

from redis.asyncio import Redis

from functions.bridge.models import LONGEST, Cache
from functions.common.errors import refuse

#: Before every key, so a function never reads or changes one of the platform's.
PREFIX = "functions:cache:"
MAX_VALUE = 256 * 1024


async def use(redis: Redis | None, asked: Cache) -> Any:
    """Do what was *asked* and return the value there is after it."""
    if redis is None:
        raise refuse("This project has no cache.", "no_cache", 503)
    key, ttl = PREFIX + asked.key, asked.ttl or LONGEST
    if asked.do == "get":
        held = await redis.get(key)
        return None if held is None else json.loads(held)
    if asked.do == "increment":
        async with redis.pipeline(transaction=True) as together:
            together.incrby(key, asked.by)
            together.expire(key, ttl, nx=True)  # counted from the first one, so "5 a minute" is a minute long
            return (await together.execute())[0]
    if asked.do == "delete":
        await redis.delete(key)
        return asked.value
    text = json.dumps(asked.value)
    if len(text) > MAX_VALUE:
        raise refuse("The cache takes values of up to 256 KB.", "too_large", 413)
    await redis.set(key, text, ex=ttl)
    return asked.value
