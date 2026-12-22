"""``python -m flowrun worker`` and ``python -m flowrun scheduler``."""

from __future__ import annotations

import asyncio
import sys

from flowrun.jobs.runner import run


def main() -> None:
    role = sys.argv[1] if len(sys.argv) > 1 else ""
    if role not in ("worker", "scheduler"):
        raise SystemExit("usage: python -m flowrun worker|scheduler")
    asyncio.run(run(role))


if __name__ == "__main__":
    main()
