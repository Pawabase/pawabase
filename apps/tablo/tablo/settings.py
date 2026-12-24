"""Tablo's settings, from ``TABLO_*`` environment variables (or ``.env``)."""

from __future__ import annotations

from typing import Literal

from sillo.config import Config


class Settings(Config):
    #: Tablo's own tables (definitions, migrations, saved queries), and the default home of resource data.
    database_url: str = "postgres://tablo:tablo@127.0.0.1:24583/pawabase"
    #: A direct login for LISTEN (schema changes). A pooler in transaction mode cannot hold one; empty is ``database_url``.
    listen_url: str = ""
    generate_schemas: bool = False
    #: A read-only login that can see every schema. Studio browses the platform's own tables (auth, storage, flows...) with it; empty shows only what tablo can read.
    studio_database_url: str = ""
    redis_url: str = ""
    service_key: str = ""
    #: Seals what tablo keeps secret and derives the SQL role password.
    secret: str = "change-me-in-production"
    #: Where clients reach the instance.
    public_url: str = "http://localhost"
    project_name: str = "Pawabase"
    idhub_url: str = "http://idhub:38471"
    control_url: str = "http://control:31748"
    #: Where resource data lives. Empty is ``database_url``. One Postgres schema either way.
    data_url: str = ""
    data_pool_max: int = 5
    #: Quiet connections are closed after this many seconds.
    data_idle_seconds: float = 60.0
    #: ``role`` runs developers' SQL as a login role confined to the data schema (tablo's database user needs ``CREATEROLE``).
    sql_isolation: Literal["role", "off"] = "role"
    query_timeout: float = 15.0
    #: How long loaded definitions are served before their version is checked again, in seconds.
    state_ttl: float = 1.0
    #: How long a released API version is kept before control is asked again (its events drop it sooner).
    version_ttl: float = 30.0
    change_capture: bool = True
    #: Background loops (change capture, the event reader). Off in tests, which call them directly.
    run_workers: bool = True
    #: The parts of the instance left out (``PAWABASE_OFF``), so Studio can say so: ``flowrun,logs``.
    off: str = ""
    debug: bool = False

    class Env:
        env_prefix = "TABLO_"
