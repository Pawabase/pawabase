"""Mindr's settings, from ``MINDR_*`` environment variables (or ``.env``)."""

from __future__ import annotations

from sillo.config import Config


class Settings(Config):
    database_url: str = "postgres://mindr:mindr@127.0.0.1:24583/mindr"
    generate_schemas: bool = False
    redis_url: str = ""
    service_key: str = ""
    #: Encrypts the providers' keys.
    secret: str = "change-me-in-production"
    public_url: str = "http://localhost"
    project_ref: str = "local"
    kessi_url: str = "http://kessi:38471"
    #: Tablo's database: definitions and each environment's tables. Empty keeps the store tests inject.
    data_url: str = "postgres://tablo:tablo@127.0.0.1:24583/tablo"
    tablo_url: str = "http://tablo:29653"
    binx_url: str = "http://binx:35219"
    pingr_url: str = "http://pingr:41827"
    hustl_url: str = "http://hustl:46093"
    nesto_url: str = "http://nesto:31748"
    tendo_url: str = "http://tendo:27364"
    #: ``local`` and ``testing`` let agents and providers reach private addresses.
    app_env: str = "production"
    #: Hosts models, apps and pages may be read from although they resolve to a private address, separated by commas.
    outbound_allow_hosts: str = ""
    #: The background worker: embedding documents, agent runs nobody waits for, Pawa's tasks.
    run_workers: bool = True
    #: Looks for Pawa's tasks whose time has come. One process at a time does, holding a lease in Redis.
    run_scheduler: bool = True
    debug: bool = False

    # ── Pawa, the builder ───────────────────────────────────────────────────
    #: Whether people may use it. Off, Studio says it is still in development.
    builder_enabled: bool = False
    builder_groq_key: str = ""
    #: Groq's models, each tried in turn when one is out of its tokens for the minute.
    builder_models: str = "openai/gpt-oss-120b,qwen/qwen3.8-27b"
    #: Tasks an environment may keep.
    pawa_tasks_max: int = 10

    class Env:
        env_prefix = "MINDR_"
