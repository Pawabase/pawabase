"""Which database this project is on, and what that leaves out. Studio asks once and says so where each feature is."""

from __future__ import annotations

from gatekit.data import NeedsPostgres
from sillo import HttpContext, Router

from tablo.container import Tablo
from tablo.platform.http import MANAGE

#: What only a project on Postgres can do, by the names Studio knows them.
NEEDS_POSTGRES = ("vector", "capture", "connect", "search_ranking", "index_methods", "query_insights", "logs")


def off_parts(value: str) -> list[str]:
    return sorted({part.strip() for part in value.split(",") if part.strip()})


def refuse_vectors(dialect: str | None, fields: list[dict]) -> None:
    """A vector column on SQLite would be text nothing can search: better refused when it is made than when it is first used."""
    if dialect == "sqlite" and (names := [f.get("name") for f in fields if f.get("type") == "vector"]):
        raise NeedsPostgres(f"The vector field {names[0]!r}")


def register(r: Router, tablo: Tablo) -> None:
    @r.get("/database/engine", auth=MANAGE, tags=["database"], summary="The database this project is on, and what it leaves out")
    async def engine(ctx: HttpContext):
        dialect = (await (await tablo.state()).source()).dialect
        return {
            "engine": dialect,
            "needs_postgres": list(NEEDS_POSTGRES) if dialect == "sqlite" else [],
            "off": off_parts(tablo.settings.off),
        }
