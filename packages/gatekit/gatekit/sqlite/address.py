"""Where a project on SQLite keeps its data: one folder, one file per schema.

A project on Postgres has one database split into schemas (``public``, ``meta``, ``idhub``, …). On SQLite each schema is a file of the same
name in one folder::

    /data/sqlite/public.db   the tables the project's users make
    /data/sqlite/meta.db     policies and data definitions
    /data/sqlite/idhub.db    sign-in, and so on for storage, flows, control, mail, realtime and logs

The address names the folder, and the schema the way a Postgres address does: ``sqlite:///data/sqlite?schema=public``. A service opens the file
of its own schema and attaches the ones it shares, so ``meta.pb_policies`` means the same thing in both engines. Each file has its own write
lock: a busy flow does not hold up a sign-in.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

#: Every schema a project can have. Nothing else may be opened by name.
SCHEMAS = ("public", "meta", "idhub", "storage", "flows", "control", "mail", "realtime", "logs")


def is_sqlite(url: str | None) -> bool:
    return bool(url) and str(url).startswith("sqlite:")


@dataclass(frozen=True, slots=True)
class Address:
    folder: Path
    schema: str = "public"

    @classmethod
    def parse(cls, url: str, *, schema: str | None = None) -> Address:
        """The folder and schema *url* names. *schema* is used when it names none."""
        if not is_sqlite(url):
            raise ValueError("not a SQLite address")
        parts = urlsplit(url)
        folder = parts.netloc + parts.path
        if not folder:
            raise ValueError("a SQLite address needs a folder: sqlite:///data/sqlite")
        named = parse_qs(parts.query).get("schema", [None])[-1]
        return cls(Path(folder), check_schema(named or schema or "public"))

    def of(self, schema: str) -> Address:
        return Address(self.folder, check_schema(schema))

    @property
    def file(self) -> Path:
        return self.file_of(self.schema)

    def file_of(self, schema: str) -> Path:
        return self.folder / f"{check_schema(schema)}.db"

    def url(self, schema: str | None = None) -> str:
        return f"sqlite://{self.folder}?schema={schema or self.schema}"


def check_schema(name: str) -> str:
    if name not in SCHEMAS:
        raise ValueError(f"there is no schema {name!r}")
    return name
