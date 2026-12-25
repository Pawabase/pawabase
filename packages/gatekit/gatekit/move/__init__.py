"""Moving a project from SQLite files to Postgres.

Every service first makes its own tables in an empty Postgres, the way it does on any new project. Then each file's rows are copied into the schema of
the same name and both sides are compared, row by row. The files are only read. What is here knows nothing about any one service; the project's own
tables, which come from its definitions, are ``tablo.database.move``.
"""

from gatekit.move.copying import Copied, copy_table, empty, move_sequences
from gatekit.move.source import Column, Files, Table
from gatekit.move.values import Unfit

__all__ = ["Column", "Copied", "Files", "Table", "Unfit", "copy_table", "empty", "move_sequences"]
