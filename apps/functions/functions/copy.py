"""``python -m functions.copy save > file`` and ``load < file``: what the running service holds, for a backup.

Functions, values, schedules and webhooks are not in the project's database, so the server's backup (docker/vm/backup.sh) and
``bin/pawabase backup`` add them this way.
"""

from __future__ import annotations

import gzip
import sys

import httpx

from functions.settings import Settings


def main(what: str) -> None:
    settings = Settings()
    with httpx.Client(base_url=f"http://127.0.0.1:{settings.port}", headers={"apikey": settings.service_key}, timeout=120) as http:
        if what == "save":
            sys.stdout.buffer.write(gzip.compress(http.get("/internal/v1/copy").raise_for_status().content))
        elif what == "load":
            http.put("/internal/v1/copy", content=gzip.decompress(sys.stdin.buffer.read())).raise_for_status()
        else:
            sys.exit("usage: python -m functions.copy save | load")


if __name__ == "__main__":
    main(*sys.argv[1:2] or [""])
