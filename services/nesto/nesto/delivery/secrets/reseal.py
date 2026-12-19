"""``python -m nesto.delivery.secrets.reseal``: seal existing secrets for their own environment.

Secrets sealed before environments had keys of their own open under the master key and keep working; nothing requires rewriting them. This
does it anyway, for an instance that wants every secret bound to its environment. Safe to run twice (a value already bound is left alone);
``--dry-run`` only counts. The secrets of webhooks and inbound hooks are hustl's to reseal.
"""

from __future__ import annotations

import argparse
import asyncio

from sillo.record import DatabaseConfig, DatabaseManager

from nesto.delivery.secrets.models import Secret
from nesto.delivery.secrets.sealing import SecretBox
from nesto.settings import Settings


async def reseal(box: SecretBox, *, dry_run: bool = False) -> dict[str, dict[str, int]]:
    """Seal every legacy ciphertext for its row's environment. Returns counts per model."""
    counts = {"sealed": 0, "already_bound": 0, "unreadable": 0, "empty": 0}
    for row in await Secret.all():
        if not row.ciphertext:
            counts["empty"] += 1
        elif box.is_bound(row.ciphertext):
            counts["already_bound"] += 1
        else:
            try:
                sealed = box.seal(box.open(row.ciphertext), row.env)
            except Exception:  # noqa: BLE001 - sealed under another master key: leave it as it is
                counts["unreadable"] += 1
                continue
            counts["sealed"] += 1
            if not dry_run:
                row.ciphertext = sealed
                await row.save(update_fields=["ciphertext"])
    return {"Secret": counts}


async def run(dry_run: bool) -> dict[str, dict[str, int]]:
    settings = Settings()
    database = DatabaseManager(DatabaseConfig(url=settings.database_url)).register_models("nesto.delivery.secrets.models")
    await database.init()
    try:
        return await reseal(SecretBox(settings.secret), dry_run=dry_run)
    finally:
        await database.close()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m nesto.delivery.secrets.reseal", description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="count what would change, change nothing")
    arguments = parser.parse_args(argv)
    for name, counts in asyncio.run(run(arguments.dry_run)).items():
        print(f"{name}: " + ", ".join(f"{key}={value}" for key, value in counts.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
