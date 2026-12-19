"""Pingr's settings, from ``PINGR_*`` environment variables (or ``.env``)."""

from __future__ import annotations

from sillo.config import Config


class Settings(Config):
    #: Pingr's own database: channel rules, durable messages, usage.
    database_url: str = "postgres://pingr:pingr@127.0.0.1:24583/pingr"
    generate_schemas: bool = False
    #: The instance's Redis: the event stream, and the fan-out between pingr's processes. Empty keeps one process to itself.
    redis_url: str = ""
    kessi_url: str = "http://kessi:38471"
    #: Tablo's database: definitions and each environment's tables. Empty keeps the store tests inject.
    data_url: str = "postgres://tablo:tablo@127.0.0.1:24583/tablo"
    tablo_url: str = "http://tablo:29653"
    service_key: str = ""
    #: Read the instance's event stream (record changes, definitions, environments). Off in tests, which call the handler directly.
    run_workers: bool = True
    debug: bool = False

    #: Seconds channel rules and resource definitions are trusted, and how much longer while their owner cannot answer.
    config_ttl: float = 10
    stale_config_ttl: float = 300

    # ── what one connection may do ───────────────────────────────────────
    max_channels: int = 100
    #: Live queries one connection may hold open, and how long a burst of writes is gathered before they are re-run.
    max_live_queries: int = 25
    live_query_debounce: float = 0.1
    max_message_bytes: int = 64 * 1024
    max_payload_bytes: int = 32 * 1024
    max_presence_bytes: int = 2 * 1024
    rate_per_second: float = 20.0
    rate_burst: int = 40
    abuse_strikes: int = 5
    idle_timeout: float = 300.0
    #: Connections an environment, and a person, may hold across every process. 0 is no limit.
    max_connections_per_env: int = 0
    max_connections_per_identity: int = 20

    # ── history ──────────────────────────────────────────────────────────
    max_history: int = 1000
    history_bytes: int = 256 * 1024
    #: Default retention for a durable channel's messages when its own rule doesn't set one. 0 keeps them forever.
    realtime_retention_seconds: int = 7 * 24 * 3600

    # ── processes ────────────────────────────────────────────────────────
    #: A process silent for this long is taken for dead and the people connected to it leave presence.
    presence_ttl: float = 45.0
    heartbeat_interval: float = 10.0
    sweep_interval: float = 15.0
    forward_queue_size: int = 1000
    drain_grace: float = 5.0

    class Env:
        env_prefix = "PINGR_"
