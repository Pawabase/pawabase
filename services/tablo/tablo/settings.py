"""Tablo's settings, from ``TABLO_*`` environment variables (or ``.env``)."""

from __future__ import annotations

from typing import Literal

from sillo.config import Config


class Settings(Config):
    #: Tablo's own tables (definitions, migrations, saved queries), and the default home of the environments' data.
    database_url: str = "postgres://tablo:tablo@127.0.0.1:24583/tablo"
    generate_schemas: bool = False
    redis_url: str = ""
    service_key: str = ""
    #: Seals what tablo keeps secret and derives each environment's SQL role password.
    secret: str = "change-me-in-production"
    #: Where clients reach the instance; connectors enroll against it.
    public_url: str = "http://localhost"
    project_name: str = "Pawabase"
    kessi_url: str = "http://kessi:38471"
    nesto_url: str = "http://nesto:31748"
    #: Where resource data lives, ``{env}`` filled in. Empty is ``database_url``. One Postgres schema per environment either way;
    #: ``<ENVIRONMENT>_DATA_URL`` gives one environment a database of its own.
    data_url: str = ""
    data_pool_max: int = 5
    #: A quiet environment's connections are closed after this many seconds.
    data_idle_seconds: float = 60.0
    #: ``role`` runs developers' SQL as a login role confined to the environment's schema (tablo's database user needs ``CREATEROLE``).
    sql_isolation: Literal["role", "off"] = "role"
    query_timeout: float = 15.0
    #: How long loaded definitions are served before their version is checked again, in seconds.
    env_state_ttl: float = 1.0
    #: How long a released API version is kept before nesto is asked again (its events drop it sooner).
    version_ttl: float = 30.0
    change_capture: bool = True
    connector_install_url: str = ""
    #: Background loops (change capture, the event reader). Off in tests, which call them directly.
    run_workers: bool = True
    debug: bool = False

    class Env:
        env_prefix = "TABLO_"
