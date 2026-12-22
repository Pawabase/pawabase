import argparse
from pathlib import Path

from .render import build
from .theme import DIST


def main() -> None:
    parser = argparse.ArgumentParser(prog="pawabase-badges", description="Build the README banner and the Nobus badge.")
    parser.add_argument("--out", type=Path, default=DIST, help="where to write (default: badges/dist)")
    parser.add_argument("--png", action="store_true", help="also write PNGs (needs playwright and its Chromium)")
    args = parser.parse_args()
    for path in build(args.out, png=args.png):
        print(path)
