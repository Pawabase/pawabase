"""Start the runtime once while the image is built, so what it compiles is kept in the image."""

from __future__ import annotations

import asyncio
import sys

from functions.runtime.manager import Runtime
from functions.settings import Settings


async def main() -> int:
    runtime = Runtime(Settings())
    runtime.start()
    for _ in range(600):
        if await runtime.ready():
            break
        await asyncio.sleep(0.5)
    else:
        return 1
    answer = await runtime.run(
        {
            "code": "module.exports = () => 'warm'",
            "env": {},
            "user": None,
            "method": "GET",
            "url": "http://localhost/",
            "path": "/",
            "headers": {},
        },
        b"",
    )
    await asyncio.sleep(2)  # the compiled runner is written in the background
    await runtime.stop()
    return 0 if answer.body == b"warm" else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
