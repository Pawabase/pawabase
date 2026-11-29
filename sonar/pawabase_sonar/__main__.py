"""``python -m pawabase_sonar [--url URL] [--key KEY] [--project SLUG] [--window MINUTES] [--trace REF]``

The backend's agent address and a read key come from the flags, else ``SONAR_URL`` and ``SONAR_KEY``, else ``SONAR_KEY_FILE`` (a file holding
the key). Make a read key on the backend with ``make sonar-key`` (or ``pawabase-server agent key create sonar --role read``).
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .app import Sonar
from .client import Backend
from .format import WINDOWS


def read_key(flag: str | None) -> str | None:
    if flag:
        return flag.strip()
    if os.environ.get("SONAR_KEY"):
        return os.environ["SONAR_KEY"].strip()
    file = os.environ.get("SONAR_KEY_FILE")
    if file and Path(file).expanduser().exists():
        return Path(file).expanduser().read_text().strip() or None
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sonar",
        description="Watch failures across the Pawabase platform live, and open any trace.",
    )
    parser.add_argument(
        "--url",
        default=os.environ.get("SONAR_URL", "http://127.0.0.1:8090"),
        help="the backend agent's address",
    )
    parser.add_argument("--key", help="a read key for the agent (or SONAR_KEY / SONAR_KEY_FILE)")
    parser.add_argument(
        "--project",
        default=os.environ.get("SONAR_PROJECT") or None,
        help="start showing only this project",
    )
    parser.add_argument(
        "--window",
        type=int,
        default=60,
        choices=WINDOWS,
        help="minutes to look back over (w cycles it)",
    )
    parser.add_argument(
        "--trace",
        help="open straight on this trace: a request id, or job:… flow:… event:… webhook:… mail:…",
    )
    args = parser.parse_args(argv)
    key = read_key(args.key)
    if not key:
        print(
            "sonar: no key. Pass --key, or set SONAR_KEY. Make a read key on the backend: make sonar-key",
            file=sys.stderr,
        )
        return 2
    Sonar(Backend(args.url, key), minutes=args.window, project=args.project, trace=args.trace).run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
