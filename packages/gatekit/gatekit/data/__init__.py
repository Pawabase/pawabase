"""Resource tables in the project's database: definitions, rows, SQL and vector search."""

from gatekit.data.memory import MemoryData
from gatekit.data.pg import DataUnavailable, PostgresData, data_schema_name
from gatekit.data.sqlite import NeedsPostgres, SqliteData
from gatekit.sqlite.address import is_sqlite

__all__ = ["DataUnavailable", "MemoryData", "NeedsPostgres", "PostgresData", "SqliteData", "data_for", "data_schema_name"]


def data_for(url: str) -> PostgresData:
    """The project's tables at *url*, on whichever engine it names."""
    return SqliteData(url) if is_sqlite(url) else PostgresData(url)
