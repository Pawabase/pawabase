"""Nesto's settings, from ``NESTO_*`` environment variables (or ``.env``). Each domain adds its own under its heading."""

from __future__ import annotations

from sillo.config import Config


class Settings(Config):
    database_url: str = "postgres://nesto:nesto@127.0.0.1:24583/nesto"
    generate_schemas: bool = False
    redis_url: str = ""
    service_key: str = ""
    #: Encrypts what nesto keeps secret (environment secrets, provider credentials).
    secret: str = "change-me-in-production"
    public_url: str = "http://localhost"
    project_ref: str = "local"
    kessi_url: str = "http://kessi:38471"
    #: Tablo's database, when nesto reads or writes rows itself. Empty keeps the HTTP data API.
    data_url: str = ""
    tablo_url: str = "http://tablo:29653"
    binx_url: str = "http://binx:35219"
    pingr_url: str = "http://pingr:41827"
    hustl_url: str = "http://hustl:46093"
    mindr_url: str = "http://mindr:52861"
    tendo_url: str = "http://tendo:27364"
    #: Background loops (event readers, schedulers). Off in tests, which call them directly.
    run_workers: bool = True
    debug: bool = False

    # ── observe ─────────────────────────────────────────────────────────────
    #: Days each log is kept, unless the project's plan says otherwise. 0 keeps it.
    request_retention_days: int = 14
    audit_retention_days: int = 365
    alarm_event_retention_days: int = 0
    activity_retention_days: int = 90
    #: Seconds between looks at each service for the status page's history. 0 never looks.
    status_probe_interval: float = 300
    mcp_enabled: bool = True
    #: Where a request came from: the header a CDN writes its country in (``cf-ipcountry``), and/or a MaxMind-format country database.
    #: The header is believed only from ``trusted_proxies`` (``private``, ``none``, or addresses and ranges separated by commas).
    country_header: str = ""
    geoip_database: str = ""
    trusted_proxies: str = "private"
    #: The instance's own limits, shown by ``configuration`` and ``capacity`` (0: none). The services enforce them.
    max_environments: int = 0
    max_users: int = 0
    max_api_keys_per_environment: int = 0
    max_upload_bytes: int = 50 * 1024 * 1024

    # ── delivery ────────────────────────────────────────────────────────────
    #: The free sender: the SMTP service environments without a provider of their own use. Without a host, mail is logged and not sent.
    mail_host: str = ""
    mail_port: int = 587
    mail_username: str = ""
    mail_password: str = ""
    mail_from: str = ""
    mail_reply_to: str = ""
    mail_use_ssl: bool | None = None
    mail_use_tls: bool | None = None
    mail_suppress: bool = False
    #: Pawabase's own Sendly account. With a key set it is the free sender and ``mail_*`` is only the fallback. ``sendly_from`` must be on a
    #: domain verified there; ``sendly_webhook_secret`` signs what Sendly posts to ``/mail/v1/hooks/sendly``.
    sendly_key: str = ""
    sendly_from: str = ""
    sendly_base_url: str = "https://api.sendlyai.com"
    sendly_webhook_secret: str = ""
    sendly_timeout: float = 15.0
    #: Days the mail log is kept, unless the project's plan says otherwise. 0 keeps it.
    mail_log_retention_days: int = 0
    #: Hosts integrations may call although they resolve to a private address, separated by commas.
    outbound_allow_hosts: str = ""
    #: Seconds an environment's mail provider, secrets and integration tables are held in memory. A change made here shows at once.
    delivery_cache_ttl: float = 5.0

    # ── control ─────────────────────────────────────────────────────────────
    project_name: str = "Pawabase"
    app_env: str = "production"
    #: Signs the tokens Cloud gives Studio for this instance. Empty: ``/studio`` refuses everyone.
    studio_api_secret: str = ""
    #: Where Studio is served from, separated by commas.
    studio_origins: str = ""
    #: How hustl reaches nesto to run a queued job (an import).
    control_callback_url: str = "http://nesto:31748"

    class Env:
        env_prefix = "NESTO_"
