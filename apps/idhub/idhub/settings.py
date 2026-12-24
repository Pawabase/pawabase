"""Idhub's settings, from ``IDHUB_*`` environment variables (or ``.env``)."""

from __future__ import annotations

from sillo.config import Config


class Settings(Config):
    #: Public keys of whoever signs this project's API keys, as ``kid:key`` entries (comma separated). A key they signed needs no lookup here.
    edge_public_keys: str = ""
    #: Idhub's own database (its own role, its own database in the instance's Postgres).
    database_url: str = "postgres://idhub:idhub@127.0.0.1:24583/pawabase"
    #: The instance's Redis: events, revoked keys, rate limits. Empty keeps them in memory (tests, a lone process).
    redis_url: str = ""
    #: Create tables at start instead of through migrations: tests and throwaway setups only.
    generate_schemas: bool = False
    #: The instance secret. Signing keys, TOTP secrets and SSO client secrets are encrypted with keys derived from it; links are signed with it.
    secret: str = "change-me-in-production"
    #: Lets the platform create the first API keys before any exist (header ``x-idhub-admin``). Empty turns that door off.
    admin_token: str = ""
    #: The instance's public address: the token issuer, and where links and callbacks point when an environment has no site URL.
    public_url: str = "http://localhost"
    audience: str = "pawabase"
    project_ref: str = "local"
    #: Whether a new instance starts open to sign-ups. Only its first start reads this; after that it is the ``signup_enabled`` auth setting.
    signup_enabled: bool = True
    #: Failed sign-ins before a temporary lock, and its length, when an environment sets none.
    lockout_threshold: int = 8
    lockout_minutes: int = 15
    #: The most active users an environment may have; 0 is unlimited.
    max_users: int = 0
    #: How long an environment's auth settings are cached in a process.
    config_ttl: int = 30
    #: Password hashing threads (0: half the CPUs) and how long a sign-in waits for one before 503.
    hash_workers: int = 0
    hash_wait_seconds: float = 3.0
    #: bcrypt cost for new passwords (10 is about 0.1 s of CPU, 12 about 0.4 s). Existing hashes keep working.
    hash_rounds: int = 10
    #: Guests nobody used for this many days are removed; 0 keeps them.
    guest_retention_days: int = 30
    #: control, which sends the instance's mail, and the secret key idhub calls it with. Empty keeps mail in the outbox only.
    mail_url: str = ""
    mail_key: str = ""
    #: storage_api, which stores profile pictures, and the secret key idhub calls it with.
    storage_url: str = ""
    storage_key: str = ""
    debug: bool = False

    class Env:
        env_prefix = "IDHUB_"

    @property
    def issuer(self) -> str:
        return self.public_url.rstrip("/")
