"""A project on SQLite instead of Postgres: one file per schema, in one folder. See :mod:`gatekit.sqlite.address`."""

from gatekit.sqlite.address import SCHEMAS, Address, is_sqlite

__all__ = ["SCHEMAS", "Address", "is_sqlite"]
