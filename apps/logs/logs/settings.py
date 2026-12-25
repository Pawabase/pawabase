"""What the log service is told by its environment (``LOGS_<NAME>``)."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    database_url: str = ""  # postgres://… or, for a project on SQLite, sqlite:///<folder>
    project: str = "local"  # the project's name, as alert messages say it
    token: str = ""  # what this instance's services send with (they are on the instance's own network)
    public_keys: str = ""  # the project's public signing keys (``kid:key,...``): a Studio token is valid when one of them signed it
    access_log: str = "/front-logs/access.log"  # the front door's access log, read as it grows ("" = off)
    access_log_max_mb: int = 100  # emptied once read when it grows past this
    pgbouncer_log: str = "/pgb-logs/pgbouncer.log"  # the pooler's own log (text), read as it grows ("" = off)
    leader_url: str = ""  # a direct connection for the leader lock: a session lock cannot live on a pooled connection. Empty is database_url
    postgres_log: str = "/pg-logs/postgres*.json"  # the database's own log (JSON lines), a file for each hour of the day, read as they grow ("" = off)
    max_ok_per_batch: int = 2000
    requests_days: int = 7
    logs_days: int = 7
    minute_days: int = 30
    hour_days: int = 400
    max_mb: int = 0  # on SQLite, the most the logs' file may hold; the oldest rows go first (0 = no limit)
    alert_interval: int = 15
    detect_interval: int = 60
    retention_interval: int = 3600
    private_webhooks: bool = False  # let alerts call private addresses and plain http: only for trying webhooks on your own machine
    debug: bool = False


def load() -> Settings:
    """Each field from ``LOGS_<NAME>``, converted to the type of its default."""
    values = {}
    for name, spec in Settings.__dataclass_fields__.items():
        text = os.environ.get(f"LOGS_{name.upper()}")
        if text:
            kind = type(spec.default)
            values[name] = text.lower() in ("1", "true", "yes") if kind is bool else kind(text)
    return Settings(**values)
