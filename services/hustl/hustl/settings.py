"""Hustl's settings, from ``HUSTL_*`` environment variables (or ``.env``)."""

from __future__ import annotations

from sillo.config import Config


class Settings(Config):
    database_url: str = "postgres://hustl:hustl@127.0.0.1:24583/hustl"
    generate_schemas: bool = False
    redis_url: str = ""
    service_key: str = ""
    #: Encrypts what hustl keeps secret (webhook signing secrets).
    secret: str = "change-me-in-production"
    public_url: str = "http://localhost"
    project_ref: str = "local"
    project_name: str = "Pawabase"
    kessi_url: str = "http://kessi:38471"
    #: Tablo's database: definitions and each environment's tables. Empty keeps the in-memory store tests inject.
    data_url: str = "postgres://tablo:tablo@127.0.0.1:24583/tablo"
    tablo_url: str = "http://tablo:29653"
    binx_url: str = "http://binx:35219"
    pingr_url: str = "http://pingr:41827"
    mindr_url: str = "http://mindr:52861"
    nesto_url: str = "http://nesto:31748"
    tendo_url: str = "http://tendo:27364"
    #: ``local`` and ``testing`` let webhooks reach private addresses.
    app_env: str = "production"
    debug: bool = False
    trusted_proxy_hops: int = 0
    trusted_proxies: str = ""

    #: ``process``: the app starts the worker and the scheduler as child processes and restarts them. ``inline``: both run inside the
    #: app. ``external``: something else runs ``python -m hustl worker`` and ``python -m hustl scheduler``.
    worker_mode: str = "process"
    #: Put the worker or the scheduler inside the server process. Off unless asked for; tests set ``worker_mode="inline"``.
    inline_worker: bool = False
    inline_scheduler: bool = False
    worker_concurrency: int = 4
    #: Extra queues the worker serves, comma-separated.
    worker_queues: str = ""
    drain_grace: float = 5.0
    query_timeout: float = 15.0
    #: Hosts flows may call although they resolve to a private address, comma-separated.
    outbound_allow_hosts: str = ""
    #: A directory with ``routes.py``, ``policies.py`` and ``transformers.py`` of the operator's own code.
    code_path: str = "code"
    #: Seconds an environment's settings, tables, schemas and secrets are kept after they were read from their owner.
    remote_ttl: float = 30.0

    #: Days each log is kept; 0 keeps it for ever. A plan limit of the same name wins.
    flow_run_retention_days: int = 0
    event_log_retention_days: int = 0
    webhook_delivery_retention_days: int = 0
    job_run_retention_days: int = 0

    class Env:
        env_prefix = "HUSTL_"

    def validate_for_production(self) -> list[str]:
        """Name every development default still in place."""
        problems = []
        if self.worker_mode not in ("process", "external", "inline"):
            problems.append("PAWABASE_WORKER_MODE must be 'process' or 'external'")
        if self.secret.startswith("change-me") or len(self.secret) < 32:
            problems.append("HUSTL_SECRET must be set to a random value of 32+ characters")
        return problems
