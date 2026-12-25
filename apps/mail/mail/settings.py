"""Mail's settings, from ``MAIL_*`` environment variables (or ``.env``)."""

from __future__ import annotations

from sillo.config import Config


class Settings(Config):
    database_url: str = "postgres://mail:mail@127.0.0.1:24583/pawabase"
    generate_schemas: bool = False
    redis_url: str = ""
    service_key: str = ""
    #: Seals the provider's password or key.
    secret: str = "change-me-in-production"
    idhub_url: str = "http://idhub:38471"
    #: Where ``secret://NAME`` values are read. Only asked when the provider uses one.
    control_url: str = "http://control:31748"
    #: Where to ask which flows send a template. Empty when the project has no Flowrun.
    flowrun_url: str = ""
    #: The delivery loop. Off in tests, which call it directly.
    run_workers: bool = True
    debug: bool = False

    #: The instance's own sender, for a project that saved no provider. Without a host or a Sendly key, mail is logged and not sent.
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_ssl: bool | None = None
    smtp_use_tls: bool | None = None
    sender: str = ""
    reply_to: str = ""
    suppress: bool = False
    #: The instance's own Sendly account. With a key set it is the sender and ``smtp_*`` is only the fallback. ``sendly_from`` must be on a
    #: domain verified there; ``sendly_webhook_secret`` signs what Sendly posts to ``/mail/v1/hooks/sendly``.
    sendly_key: str = ""
    sendly_from: str = ""
    sendly_base_url: str = "https://api.sendlyai.com"
    sendly_webhook_secret: str = ""
    sendly_timeout: float = 15.0
    #: Days the mail log is kept, unless the project's plan says otherwise. 0 keeps it.
    log_retention_days: int = 0
    #: Seconds the project's provider and limits are held in memory. A change made here shows at once.
    cache_ttl: float = 5.0

    class Env:
        env_prefix = "MAIL_"
