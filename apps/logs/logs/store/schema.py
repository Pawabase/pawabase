"""The database: plain tables with an index on time, and rollups kept as data arrives. Old rows are deleted in small batches (``retention``).

``requests`` can be thinned under a flood; ``rollup_*`` never are, so every total, chart, percentile and top list is exact.
"""

from __future__ import annotations

import re

import asyncpg

from logs.store import lite

#: Upper bounds of the latency buckets, in microseconds. One more bucket catches everything slower.
BOUNDS_US = (1_000, 2_000, 5_000, 10_000, 25_000, 50_000, 100_000, 250_000, 500_000, 1_000_000, 2_500_000, 5_000_000, 10_000_000)
BUCKETS = len(BOUNDS_US) + 1
LAT = tuple(f"lat{i}" for i in range(1, BUCKETS + 1))  # the histogram's columns on SQLite, which has no arrays
#: What traffic is broken down by, each with exact counts and latencies.
DIMENSIONS = ("route", "ip", "key", "country", "status", "agent")

_COUNTS = "n bigint NOT NULL DEFAULT 0, dur_us bigint NOT NULL DEFAULT 0, bytes_in bigint NOT NULL DEFAULT 0, bytes_out bigint NOT NULL DEFAULT 0, lat int[] NOT NULL"

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS tail_state (file text PRIMARY KEY, inode bigint NOT NULL, off bigint NOT NULL);
CREATE TABLE IF NOT EXISTS requests (  -- one row for each request the front door answered
    id bigserial PRIMARY KEY, ts timestamptz NOT NULL, method text, path text, status smallint NOT NULL,
    duration_us int NOT NULL DEFAULT 0, bytes_in bigint NOT NULL DEFAULT 0, bytes_out bigint NOT NULL DEFAULT 0,
    ip text, country text, service text, role text, key_id text, ua text, request_id text,
    route text, agent text,
    origin_us int,    -- time spent in the service; the rest of duration_us is the front door and the client's network
    user_id text
);
CREATE INDEX IF NOT EXISTS requests_ts ON requests (ts DESC, id DESC);
CREATE INDEX IF NOT EXISTS requests_status ON requests (status, ts DESC) WHERE status >= 400;
CREATE INDEX IF NOT EXISTS requests_request_id ON requests (request_id) WHERE request_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS logs (  -- one line a service wrote, or one thing that was done
    id bigserial PRIMARY KEY, ts timestamptz NOT NULL, source text NOT NULL, level text NOT NULL DEFAULT 'info',
    message text NOT NULL, request_id text, fields jsonb,
    user_id text,     -- who was signed in when it happened; none = nobody
    role text,
    action text       -- set when the line records something that was done (auth.login, db.query) rather than something that was said
);
CREATE INDEX IF NOT EXISTS logs_ts ON logs (ts DESC, id DESC);
CREATE INDEX IF NOT EXISTS logs_action_ts ON logs (action, ts DESC) WHERE action IS NOT NULL;
CREATE INDEX IF NOT EXISTS logs_user ON logs (user_id, ts DESC) WHERE user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS logs_request_id ON logs (request_id) WHERE request_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS logs_message_trgm ON logs USING gin (message gin_trgm_ops);
CREATE TABLE IF NOT EXISTS traces (  -- what one request did inside one service
    ts timestamptz NOT NULL, request_id text NOT NULL, service text NOT NULL, status smallint, duration_ms double precision,
    data jsonb NOT NULL                  -- spans, policy decision, error, headers (credentials already hidden)
);
CREATE INDEX IF NOT EXISTS traces_request_id ON traces (request_id);
CREATE INDEX IF NOT EXISTS traces_ts ON traces (ts);
CREATE TABLE IF NOT EXISTS metrics (  -- one health number from one service at one moment
    ts timestamptz NOT NULL, source text NOT NULL, name text NOT NULL, value double precision NOT NULL, tags jsonb
);
CREATE INDEX IF NOT EXISTS metrics_name_ts ON metrics (name, ts DESC);
CREATE INDEX IF NOT EXISTS metrics_ts ON metrics (ts);
{"".join(f'''
CREATE TABLE IF NOT EXISTS rollup_{unit} (
    bucket timestamptz NOT NULL, service text NOT NULL, cls smallint NOT NULL, {_COUNTS},
    PRIMARY KEY (bucket, service, cls)
);''' for unit in ("minute", "hour"))}
CREATE TABLE IF NOT EXISTS rollup_dim (  -- five-minute buckets
    bucket timestamptz NOT NULL, dim text NOT NULL, name text NOT NULL, {_COUNTS},
    e4 bigint NOT NULL DEFAULT 0, e5 bigint NOT NULL DEFAULT 0,
    PRIMARY KEY (dim, bucket, name)
);
CREATE TABLE IF NOT EXISTS error_groups (  -- failures that are the same problem, once
    id bigserial PRIMARY KEY, fingerprint text NOT NULL UNIQUE, kind text NOT NULL, title text NOT NULL, service text,
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved', 'ignored')),
    n bigint NOT NULL DEFAULT 0, first_seen timestamptz NOT NULL, last_seen timestamptz NOT NULL, resolved_at timestamptz, regressed_at timestamptz,
    sample jsonb NOT NULL DEFAULT '{{}}', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS error_groups_seen ON error_groups (status, last_seen DESC);
CREATE TABLE IF NOT EXISTS error_hours (group_id bigint NOT NULL REFERENCES error_groups ON DELETE CASCADE, bucket timestamptz NOT NULL, n bigint NOT NULL, PRIMARY KEY (group_id, bucket));
CREATE TABLE IF NOT EXISTS detections (  -- things noticed without anyone writing a rule
    id bigserial PRIMARY KEY, kind text NOT NULL, subject text NOT NULL DEFAULT '', severity text NOT NULL, title text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{{}}', opened_at timestamptz NOT NULL DEFAULT now(), last_seen timestamptz NOT NULL DEFAULT now(), closed_at timestamptz,
    muted_until timestamptz
);
CREATE UNIQUE INDEX IF NOT EXISTS detections_open ON detections (kind, subject) WHERE closed_at IS NULL;
CREATE INDEX IF NOT EXISTS detections_opened ON detections (opened_at DESC);
CREATE TABLE IF NOT EXISTS alert_rules (
    id bigserial PRIMARY KEY, name text NOT NULL, metric text NOT NULL, op text NOT NULL DEFAULT '>',
    threshold double precision NOT NULL, window_s int NOT NULL DEFAULT 300, service text, route text, channel text NOT NULL DEFAULT 'webhook', webhook text, secret text,
    cooldown_s int NOT NULL DEFAULT 900, enabled boolean NOT NULL DEFAULT true,
    state text NOT NULL DEFAULT 'ok', last_value double precision, last_fired timestamptz, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS alert_events (
    id bigserial PRIMARY KEY, rule_id bigint NOT NULL, name text NOT NULL, metric text NOT NULL,
    state text NOT NULL, value double precision, threshold double precision, at timestamptz NOT NULL DEFAULT now(), delivered boolean NOT NULL DEFAULT false, detail text
);
CREATE INDEX IF NOT EXISTS alert_events_at ON alert_events (at DESC);
CREATE TABLE IF NOT EXISTS plan (id int PRIMARY KEY, body text NOT NULL);
CREATE TABLE IF NOT EXISTS deliveries (  -- the outbox: a message is stored with the event it is about, then sent until it arrives or is given up on
    id bigserial PRIMARY KEY, event_id bigint NOT NULL, url text NOT NULL, secret text, body jsonb NOT NULL,
    attempts int NOT NULL DEFAULT 0, next_at timestamptz NOT NULL DEFAULT now(), sent_at timestamptz, failed_at timestamptz, error text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS deliveries_due ON deliveries (next_at) WHERE sent_at IS NULL AND failed_at IS NULL;
"""



def for_sqlite(schema: str) -> str:
    """The same tables in SQLite's types: a moment is text that sorts by time, and searching inside messages has no index."""
    for found, said in (
        (r"id bigserial PRIMARY KEY", "id INTEGER PRIMARY KEY"), (r"CREATE INDEX [^;]* USING gin [^;]*;", ""), (r"lat int\[\] NOT NULL", ", ".join(f"{c} int NOT NULL DEFAULT 0" for c in LAT)),
        (r"\b(timestamptz|jsonb)\b", "text"), (r"\bdouble precision\b", "real"), (r"DEFAULT now\(\)", "DEFAULT (strftime('%Y-%m-%dT%H:%M:%f+00:00', 'now'))"),
    ):  # fmt: skip
        schema = re.sub(found, said, schema)
    return schema


#: Log lines do not wait until the disk has them: a crash of the database can lose the last moment of them, and nothing else. Only for the role this
#: service has to itself, never one that also writes a project's data. New connections follow it.
NO_WAIT = """
DO $$ BEGIN
  IF current_user = 'logs' AND NOT EXISTS (
      SELECT 1 FROM pg_db_role_setting s JOIN pg_roles r ON r.oid = s.setrole WHERE r.rolname = 'logs' AND s.setconfig::text LIKE '%synchronous_commit=off%') THEN
    ALTER ROLE logs SET synchronous_commit = off;
  END IF;
END $$
"""


async def migrate(pool: asyncpg.Pool | lite.Pool) -> None:
    if isinstance(pool, lite.Pool):
        async with pool.acquire() as conn:
            await conn.raw.executescript(for_sqlite(SCHEMA))
        return
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute("SELECT pg_advisory_xact_lock(8700)")
        await conn.execute(SCHEMA)
        await conn.execute(NO_WAIT)
