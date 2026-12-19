"""Tendo's settings, from ``TENDO_*`` environment variables (or ``.env``)."""

from __future__ import annotations

from dataclasses import dataclass

from sillo.config import Config

SERVICES = ("kessi", "tablo", "binx", "hustl", "nesto", "mindr", "tendo", "pingr")


@dataclass(frozen=True)
class Database:
    """One service's database: whose it is, and its name on the server."""

    service: str
    name: str


class Settings(Config):
    database_url: str = "postgres://tendo:tendo@127.0.0.1:24583/tendo"
    generate_schemas: bool = False
    redis_url: str = ""
    #: Tendo's own secret key, for calling the other services.
    service_key: str = ""
    #: Seals database backups. Losing it loses every backup sealed with it, so it needs a safe copy outside the instance.
    secret: str = "change-me-in-production"
    #: The project this instance serves.
    project_ref: str = "local"
    #: What the platform sends in ``x-tendo-token``. Empty turns that door off; agent keys (``pbag_…``) still work.
    admin_token: str = ""

    kessi_url: str = "http://kessi:38471"
    tablo_url: str = "http://tablo:29653"
    binx_url: str = "http://binx:35219"
    pingr_url: str = "http://pingr:41827"
    hustl_url: str = "http://hustl:46093"
    mindr_url: str = "http://mindr:52861"
    nesto_url: str = "http://nesto:31748"

    # ── databases and backups ───────────────────────────────────────────────

    #: Postgres as its administrator: backups, restores and server numbers.
    database_admin_url: str = ""
    #: The databases that make up the instance, backed up as one set: ``service`` or ``service=database``.
    databases: str = ",".join(SERVICES)
    s3_endpoint: str = ""
    s3_region: str = "us-east-1"
    s3_bucket: str = "pawabase"
    s3_access_key: str = ""
    s3_secret_key: str = ""
    s3_path_style: bool = True
    #: The folder backups live in, apart from the files binx keeps in the same bucket.
    backup_prefix: str = "backups"
    backup_encrypt: bool = True
    backup_keep_days: int = 14
    backup_keep_last: int = 3
    #: The most a whole set may dump to.
    backup_max_bytes: int = 20 * 1024 * 1024 * 1024
    #: How long to wait after pausing for every service to see it (their key answers live 30 seconds).
    settle_seconds: float = 35.0

    # ── the control plane ───────────────────────────────────────────────────

    #: Where instructions are asked for. Empty runs the instance on its own.
    station_url: str = ""
    station_path: str = "/rest/v1/x/cloud"
    #: The secret both sides sign with; never sent.
    station_token: str = ""
    #: The public API key the control plane wants on every call, if it wants one.
    station_api_key: str = ""
    #: This agent's name and the pool its instructions are for. Empty: the project's reference.
    station_agent_id: str = ""
    station_pool: str = ""
    station_poll_seconds: float = 5.0

    #: Background loops (schedules, the control plane). Off in tests, which call them directly.
    run_workers: bool = True
    app_env: str = "production"
    debug: bool = False

    class Env:
        env_prefix = "TENDO_"

    @property
    def agent_id(self) -> str:
        return self.station_agent_id or self.project_ref

    @property
    def pool(self) -> str:
        return self.station_pool or self.project_ref

    def database_set(self) -> list[Database]:
        found = []
        for part in self.databases.split(","):
            service, _, name = part.strip().partition("=")
            if service:
                found.append(Database(service, name or service))
        return found
