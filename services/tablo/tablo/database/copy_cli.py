"""Move environments' resource data into the database this instance is configured to use::

    python -m tablo.database.copy_cli --from 'postgres://…/old?schema={env}' [--env NAME] [--dry-run]

``{env}`` in ``--from`` is each environment's name. The target is the default data database (``TABLO_DATA_URL``, else
``TABLO_DATABASE_URL``), one schema per environment, so point the configuration at the new database first, then run this once.
"""

from __future__ import annotations

import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from tortoise import Tortoise

from tablo.database.copy import copy_resource
from tablo.definitions.models import Resource
from tablo.engine.source import DataSource
from tablo.engine.store import ResourceSpec
from tablo.platform.dburl import override, pooled, with_schema
from tablo.settings import Settings


@asynccontextmanager
async def _tables(settings: Settings) -> AsyncIterator[None]:
    """Tablo's own tables, for as long as the copy runs."""
    await Tortoise.init(db_url=settings.database_url, modules={"models": ["tablo.definitions.models"]})
    try:
        yield
    finally:
        await Tortoise.close_connections()


def _arguments(argv: list[str]) -> tuple[str, str | None, bool]:
    origin, only, dry = "", None, False
    items = iter(argv)
    for item in items:
        if item == "--from":
            origin = next(items, "")
        elif item.startswith("--from="):
            origin = item.split("=", 1)[1]
        elif item == "--env":
            only = next(items, None)
        elif item == "--dry-run":
            dry = True
        else:
            raise SystemExit(f"unknown option {item!r}")
    if not origin:
        raise SystemExit(
            "usage: python -m tablo.database.copy_cli --from <url, with {env}> [--env NAME] [--dry-run]"
        )
    return origin, only, dry


async def run(argv: list[str], settings: Settings) -> int:
    origin, only, dry = _arguments(argv)

    def say(message: str) -> None:
        print(message, flush=True)

    failed = 0
    async with _tables(settings):
        for name in sorted(set(await Resource.all().values_list("env", flat=True))):
            if only and name != only:
                continue
            if override(name, "DATA_URL"):
                say(f"{name}: has a database of its own configured; not touched")
                continue
            default = with_schema(settings.data_url or settings.database_url, name)
            target_url = pooled(default, maximum=settings.data_pool_max, idle_seconds=settings.data_idle_seconds)
            source_url = origin.replace("{env}", name)
            if source_url == default:
                say(f"{name}: the source and the target are the same database; skipped")
                continue
            say(f"{name}: {source_url.split('@')[-1]}  ->  {target_url.split('@')[-1]}")
            source = await DataSource(source_url, f"copy-from:{name}").connect()
            target = await DataSource(target_url, f"copy-to:{name}").connect()
            try:
                resources = await Resource.filter(env=name).all()
                for resource in resources:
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
