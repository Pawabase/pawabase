"""Flowrun's settings, from ``FLOWRUN_*`` environment variables (or ``.env``)."""

from __future__ import annotations

from sillo.config import Config


class Settings(Config):
    database_url: str = "postgres://flowrun:flowrun@127.0.0.1:24583/pawabase"
    generate_schemas: bool = False
    redis_url: str = ""
    service_key: str = ""
    #: Encrypts what flowrun keeps secret (webhook signing secrets).
    secret: str = "change-me-in-production"
    public_url: str = "http://localhost"
    project_ref: str = "local"
    project_name: str = "Pawabase"
    idhub_url: str = "http://idhub:38471"
    #: Tablo's database: definitions and the tables. Empty keeps the in-memory store tests inject.
    data_url: str = "postgres://tablo:tablo@127.0.0.1:24583/pawabase"
    tablo_url: str = "http://tablo:29653"
    storage_api_url: str = "http://storage_api:35219"
    realtime_url: str = "http://realtime:41827"
    control_url: str = "http://control:31748"
    #: The mail service. Empty when the project has no Mail; a step that sends an email then fails and says so.
    mail_url: str = ""
    #: ``local`` and ``testing`` let webhooks reach private addresses.
    app_env: str = "production"
    debug: bool = False
    trusted_proxy_hops: int = 0
    trusted_proxies: str = ""

    #: ``process``: the app starts the worker and the scheduler as child processes and restarts them. ``inline``: both run inside the
    #: app. ``external``: something else runs ``python -m flowrun worker`` and ``python -m flowrun scheduler``.
    worker_mode: str = "process"
    #: Put the worker or the scheduler inside the server process. Off unless asked for; tests set ``worker_mode="inline"``.
    inline_worker: bool = False
    inline_scheduler: bool = False
    worker_concurrency: int = 4
    #: Worker processes the app starts (each runs ``worker_concurrency`` jobs at once); one process is one CPU core.
    worker_processes: int = 1
    #: Events of one read from the stream that are taken in at once.
    event_parallel: int = 25
    #: Extra queues the worker serves, comma-separated.
    worker_queues: str = ""
    drain_grace: float = 5.0
    query_timeout: float = 15.0
    #: Seconds a finished run waits for others, to be written to the history together. 0 writes each one before its caller is answered.
    run_record_delay: float = 0.25
    #: Hosts flows may call although they resolve to a private address, comma-separated.
    outbound_allow_hosts: str = ""
    #: A directory with ``routes.py``, ``policies.py`` and ``transformers.py`` of the operator's own code.
    code_path: str = "code"
    #: Seconds the settings, tables, schemas and secrets are kept after they were read from their owner.
    remote_ttl: float = 30.0

    #: Days each log is kept; 0 keeps it for ever. A plan limit of the same name wins.
    flow_run_retention_days: int = 0
    event_log_retention_days: int = 0
    webhook_delivery_retention_days: int = 0
    job_run_retention_days: int = 0

    class Env:
        env_prefix = "FLOWRUN_"

    def validate_for_production(self) -> list[str]:
        """Name every development default still in place."""
        problems = []
        if self.worker_mode not in ("process", "external", "inline"):
            problems.append("PAWABASE_WORKER_MODE must be 'process' or 'external'")
        if self.secret.startswith("change-me") or len(self.secret) < 32:
            problems.append("FLOWRUN_SECRET must be set to a random value of 32+ characters")
        return problems
