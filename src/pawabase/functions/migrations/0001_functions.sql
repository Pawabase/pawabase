CREATE SCHEMA fn;
REVOKE ALL ON SCHEMA fn FROM PUBLIC;

CREATE TABLE fn.functions (
  name text PRIMARY KEY, description text NOT NULL DEFAULT '',
  access jsonb NOT NULL DEFAULT '"key"',          -- "public", "key", "signed_in", or a list of roles
  admin boolean NOT NULL DEFAULT false, sql boolean NOT NULL DEFAULT false, timeout int NOT NULL DEFAULT 30,
  version int NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE fn.versions (
  function text NOT NULL REFERENCES fn.functions ON DELETE CASCADE DEFERRABLE INITIALLY DEFERRED, version int NOT NULL,
  source text NOT NULL, code text NOT NULL,       -- what was written, and the one script made from it
  packages jsonb NOT NULL DEFAULT '{}',           -- {"zod": "3.25.1"}
  lock jsonb NOT NULL DEFAULT '{}',               -- {"name@range": "version"} of everything under them
  note text NOT NULL DEFAULT '', created_by text, created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (function, version)
);
CREATE TABLE fn.env (name text PRIMARY KEY, sealed bytea NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());

-- Calls someone waited for. What was queued is in pb.jobs
CREATE TABLE fn.calls (
  id text PRIMARY KEY, function text NOT NULL, version int NOT NULL, method text NOT NULL, path text NOT NULL, actor text, status int NOT NULL, failed boolean NOT NULL,
  ms int NOT NULL, error text, logs jsonb, at timestamptz NOT NULL
);
CREATE INDEX calls_function ON fn.calls (function, id DESC);
CREATE INDEX calls_failed ON fn.calls (id DESC) WHERE failed;
CREATE INDEX calls_at ON fn.calls (at);

CREATE TABLE fn.triggers (
  id text PRIMARY KEY, function text NOT NULL REFERENCES fn.functions ON DELETE CASCADE, kind text NOT NULL CHECK (kind IN ('event', 'schedule')),
  event text, cron text, every int, timezone text NOT NULL DEFAULT 'UTC', data jsonb, enabled boolean NOT NULL DEFAULT true,
  next_at timestamptz, last_job text, last_at timestamptz, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX triggers_function ON fn.triggers (function);
CREATE INDEX triggers_due ON fn.triggers (next_at) WHERE enabled AND kind = 'schedule';

-- Webhooks to others. Each message is a job of the kind `webhook`
CREATE TABLE fn.endpoints (
  id text PRIMARY KEY, url text NOT NULL, events text[] NOT NULL, description text NOT NULL DEFAULT '', enabled boolean NOT NULL DEFAULT true,
  sealed bytea NOT NULL, old_sealed bytea, old_until timestamptz,
  failing_since timestamptz, failures int NOT NULL DEFAULT 0, off_reason text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE fn.tries (id bigserial PRIMARY KEY, job text NOT NULL, at timestamptz NOT NULL DEFAULT now(), status int, error text, answer text NOT NULL DEFAULT '', ms int NOT NULL);
CREATE INDEX tries_job ON fn.tries (job, id);
CREATE INDEX tries_at ON fn.tries (at);

-- Webhooks from others
CREATE TABLE fn.sources (
  name text PRIMARY KEY, kind text NOT NULL, sealed bytea, function text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE fn.received (
  id text PRIMARY KEY, source text NOT NULL REFERENCES fn.sources ON DELETE CASCADE, key text, type text NOT NULL DEFAULT '', ip text, headers jsonb NOT NULL DEFAULT '{}',
  body bytea NOT NULL DEFAULT '',                 -- as it came, to the byte
  repeats int NOT NULL DEFAULT 0, refused text, job text, at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX received_once ON fn.received (source, key) WHERE key IS NOT NULL;
CREATE INDEX received_source ON fn.received (source, id DESC);
