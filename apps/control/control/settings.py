"""Control's settings, from ``CONTROL_*`` environment variables (or ``.env``). Each domain adds its own under its heading."""

from __future__ import annotations

from sillo.config import Config


class Settings(Config):
    database_url: str = "postgres://control:control@127.0.0.1:24583/pawabase"
    generate_schemas: bool = False
    redis_url: str = ""
    service_key: str = ""
    #: Encrypts what control keeps secret (environment secrets, provider credentials).
    secret: str = "change-me-in-production"
    public_url: str = "http://localhost"
    project_ref: str = "local"
    idhub_url: str = "http://idhub:38471"
    #: Tablo's database, when control reads or writes rows itself. Empty keeps the HTTP data API.
    data_url: str = ""
    tablo_url: str = "http://tablo:29653"
    storage_api_url: str = "http://storage_api:35219"
    realtime_url: str = "http://realtime:41827"
    flowrun_url: str = "http://flowrun:46093"
    #: Studio's reads of the logs come through control when it asks for several things at once. Only ever with the person's own token.
    logs_url: str = "http://logs:44219"
    #: Empty when the project has no Mail; nothing here needs it.
    mail_url: str = ""
    #: Empty when the project has no Functions, which it only has when asked for (docker/compose/functions.yml).
    functions_url: str = ""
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
    status_probe_interval: float = 60
    #: Where a request came from: the header a CDN writes its country in (``cf-ipcountry``), and/or a MaxMind-format country database.
    #: The header is believed only from ``trusted_proxies`` (``private``, ``none``, or addresses and ranges separated by commas).
    country_header: str = ""
    geoip_database: str = ""
    trusted_proxies: str = "private"
    #: The instance's own limits, shown by ``configuration`` and ``capacity`` (0: none). The services enforce them.
    max_users: int = 0
    max_api_keys: int = 0
    max_upload_bytes: int = 50 * 1024 * 1024

    # ── delivery ────────────────────────────────────────────────────────────
    #: Hosts integrations may call although they resolve to a private address, separated by commas.
    outbound_allow_hosts: str = ""
    #: Seconds the project's secrets and settings are held in memory. A change made here shows at once.
    delivery_cache_ttl: float = 5.0

    # ── control ─────────────────────────────────────────────────────────────
    project_name: str = "Pawabase"
    app_env: str = "production"
    #: Signs the tokens Cloud gives Studio for this instance. Empty: ``/studio`` refuses everyone.
    edge_public_keys: str = ""  # who signs this project's keys (kid:key, comma separated): Studio's token is one of them
    #: "self-hosted" when the instance's own Studio signs the operator in (compose sets it when EDGE_SEED is in .env); empty means Pawabase Cloud runs this project.
    studio_mode: str = ""
    #: The parts of the instance left out (``PAWABASE_OFF``), so the status page does not call them down: ``flowrun,logs``.
    off: str = ""
    #: Where Studio is served from, separated by commas.
    studio_origins: str = ""
    #: How flowrun reaches control to run a queued job (an import).
    control_callback_url: str = "http://control:31748"

    class Env:
        env_prefix = "CONTROL_"
