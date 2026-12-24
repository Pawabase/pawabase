"""Move resource data into the database this instance is configured to use::

    python -m tablo.database.copy_cli --from 'postgres://…/old' [--dry-run]

The target is the default data database (``TABLO_DATA_URL``, else ``TABLO_DATABASE_URL``), in one schema,
so point the configuration at the new database first, then run this once.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from gatekit.database import database
from gatekit.sqlite import is_sqlite
from tortoise import Tortoise

from tablo.database.copy import copy_resource
from tablo.definitions.models import Resource
from tablo.engine.source import DataSource
from tablo.engine.store import ResourceSpec
from tablo.platform.dburl import pooled, with_schema
from tablo.settings import Settings


@asynccontextmanager
async def _tables(settings: Settings) -> AsyncIterator[None]:
    """Tablo's own tables, for as long as the copy runs."""
    own = database(settings.database_url, generate_schemas=False, schema="meta")
    await Tortoise.init(db_url=own.url, modules={"models": ["tablo.definitions.models"]})
    try:
        yield
    finally:
        await Tortoise.close_connections()


def _arguments(argv: list[str]) -> tuple[str, bool]:
    origin, dry = "", False
    items = iter(argv)
    for item in items:
        if item == "--from":
            origin = next(items, "")
        elif item.startswith("--from="):
            origin = item.split("=", 1)[1]
        elif item == "--dry-run":
            dry = True
        else:
            raise SystemExit(f"unknown option {item!r}")
    if not origin:
        raise SystemExit("usage: python -m tablo.database.copy_cli --from <url> [--dry-run]")
    return origin, dry


async def run(argv: list[str], settings: Settings) -> int:
    origin, dry = _arguments(argv)

    def say(message: str) -> None:
        print(message, flush=True)

    failed = 0
    async with _tables(settings):
        default = with_schema(settings.data_url or settings.database_url)
        target_url = pooled(default, maximum=settings.data_pool_max, idle_seconds=settings.data_idle_seconds)
        source_url = with_schema(origin) if is_sqlite(origin) else origin
        if source_url == default:
            say("the source and the target are the same database; skipped")
            return 0
        say(f"{source_url.split('@')[-1]}  ->  {target_url.split('@')[-1]}")
        source = await DataSource(source_url, "copy-from").connect()
        target = await DataSource(target_url, "copy-to").connect()
        try:
            for resource in await Resource.all():
                spec = ResourceSpec.from_model(resource)
                try:
                    report = await copy_resource(source, target, spec, dry_run=dry, log=say)
                except Exception as exc:  # one table failing must not hide the others
                    failed += 1
                    say(f"  {spec.name}: FAILED {type(exc).__name__}: {exc}")
                    continue
                note = (
                    f" (columns left behind: {', '.join(report['skipped_columns'])})"
                    if report.get("skipped_columns")
                    else ""
                )
                if report["status"] == "incomplete":
                    failed += 1
                say(f"  {spec.name}: {report['status']}, {report['rows']} row(s){note}")
        finally:
            await source.close()
            await target.close()
    say(
        "dry run: nothing was written"
        if dry
        else ("finished with problems" if failed else "finished")
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(run(sys.argv[1:], Settings())))
