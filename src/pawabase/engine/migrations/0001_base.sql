CREATE SCHEMA IF NOT EXISTS pb;
REVOKE ALL ON SCHEMA pb FROM PUBLIC;

CREATE TABLE pb.settings (name text PRIMARY KEY, value jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE pb.api_keys (
  id text PRIMARY KEY, name text NOT NULL, kind text NOT NULL CHECK (kind IN ('publishable', 'secret')),
  hash text NOT NULL UNIQUE,          -- sha256: a secret key is shown once
  shown text NOT NULL,                -- the whole key when publishable, else how it starts
  created_at timestamptz NOT NULL DEFAULT now(), created_by text, revoked_at timestamptz
);
CREATE TABLE pb.signing_keys (kid text PRIMARY KEY, public text NOT NULL, sealed bytea NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), retired_at timestamptz);
-- Sessions that ended while their last token could still be used
CREATE TABLE pb.revoked (session text PRIMARY KEY, until timestamptz NOT NULL);

CREATE TABLE pb.policies (name text PRIMARY KEY, condition jsonb NOT NULL, description text NOT NULL DEFAULT '', created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());
-- Where parts other than Tablo use a policy (`files:avatars.read`): each keeps its own rows. A policy in use is not deleted.
CREATE TABLE pb.policy_uses (place text NOT NULL, policy text NOT NULL, PRIMARY KEY (place, policy));
-- A table without a row here is not in the API
CREATE TABLE pb.tables (name text PRIMARY KEY, settings jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE pb.events (
  seq bigserial PRIMARY KEY, id text NOT NULL, type text NOT NULL, data jsonb NOT NULL, actor text, depth int NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now(), sent_at timestamptz
);
CREATE INDEX events_waiting ON pb.events (seq) WHERE sent_at IS NULL;
CREATE INDEX events_recent ON pb.events (created_at);
CREATE INDEX events_type ON pb.events (type, seq DESC);

CREATE TABLE pb.jobs (
  id text PRIMARY KEY, kind text NOT NULL, target text NOT NULL, payload jsonb NOT NULL DEFAULT '{}',
  state text NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting', 'running', 'done', 'failed', 'cancelled')),
  started_by text NOT NULL DEFAULT 'queue', event_id text, depth int NOT NULL DEFAULT 0, unique_key text,
  due_at timestamptz NOT NULL DEFAULT now(), attempts int NOT NULL DEFAULT 0, max_attempts int NOT NULL DEFAULT 5, locked_until timestamptz,
  result jsonb, logs jsonb, error text, duration_ms int, created_at timestamptz NOT NULL DEFAULT now(), started_at timestamptz, finished_at timestamptz
);
CREATE INDEX jobs_due ON pb.jobs (due_at) WHERE state = 'waiting';
CREATE INDEX jobs_running ON pb.jobs (locked_until) WHERE state = 'running';
CREATE INDEX jobs_history ON pb.jobs (kind, target, id DESC);
CREATE INDEX jobs_finished ON pb.jobs (finished_at) WHERE finished_at IS NOT NULL;
CREATE UNIQUE INDEX jobs_once ON pb.jobs (kind, target, unique_key) WHERE unique_key IS NOT NULL;

-- Who changed what in Studio or with a secret key
CREATE TABLE pb.audit (id bigserial PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), actor text, action text NOT NULL, target text NOT NULL DEFAULT '', details jsonb NOT NULL DEFAULT '{}', ip text);

-- Ends a statement that would leave a row its writer may not have
CREATE FUNCTION pb.deny() RETURNS jsonb LANGUAGE plpgsql VOLATILE AS $$ BEGIN RAISE EXCEPTION 'not allowed' USING ERRCODE = 'PB403'; END $$;

-- Writes down a change as an event, in the same transaction as the change
CREATE FUNCTION pb.capture() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
DECLARE about jsonb := nullif(current_setting('pb.context', true), '')::jsonb; what text; body jsonb;
BEGIN
  IF TG_OP = 'INSERT' THEN what := 'created'; body := jsonb_build_object('record', to_jsonb(NEW));
  ELSIF TG_OP = 'UPDATE' THEN
    IF OLD IS NOT DISTINCT FROM NEW THEN RETURN NULL; END IF;
    what := 'updated'; body := jsonb_build_object('record', to_jsonb(NEW), 'previous', to_jsonb(OLD));
  ELSE what := 'deleted'; body := jsonb_build_object('record', to_jsonb(OLD)); END IF;
  INSERT INTO pb.events (id, type, data, actor, depth)
  VALUES (gen_random_uuid()::text, TG_TABLE_NAME || '.' || what, body, about->>'actor', coalesce((about->>'depth')::int, 0));
  RETURN NULL;
END $$;

-- What SQL written in Studio or by a function runs as: the project's own tables, nothing of ours
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pawabase_sql') THEN CREATE ROLE pawabase_sql NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE; END IF; END $$;
GRANT pawabase_sql TO CURRENT_USER;
GRANT USAGE, CREATE ON SCHEMA public TO pawabase_sql;
GRANT ALL ON ALL TABLES IN SCHEMA public TO pawabase_sql;
GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO pawabase_sql;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO pawabase_sql;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON SEQUENCES TO pawabase_sql;
