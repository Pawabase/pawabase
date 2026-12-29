-- Where people sign in from. A device is known by a word it keeps, of which only the hash is here
CREATE TABLE auth.devices (
  id text PRIMARY KEY, user_id text NOT NULL REFERENCES auth.users ON DELETE CASCADE, key text NOT NULL,
  label text NOT NULL, user_agent text, first_ip text, last_ip text, sign_ins int NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(), last_seen_at timestamptz NOT NULL DEFAULT now(),
  trusted_until timestamptz,          -- until then it is not asked for the second step
  UNIQUE (user_id, key)
);
CREATE INDEX devices_seen ON auth.devices (last_seen_at DESC);

-- Services and AI agents that call the project as themselves
CREATE TABLE auth.machines (
  id text PRIMARY KEY, name text NOT NULL, kind text NOT NULL CHECK (kind IN ('service', 'agent')), description text NOT NULL DEFAULT '',
  roles text[] NOT NULL DEFAULT '{}', permissions text[] NOT NULL DEFAULT '{}', org_id bigint REFERENCES auth.orgs ON DELETE CASCADE,
  app_metadata jsonb NOT NULL DEFAULT '{}', created_by text, disabled_at timestamptz, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX machines_name ON auth.machines (lower(name));
CREATE INDEX machines_org ON auth.machines (org_id) WHERE org_id IS NOT NULL;

-- Keys that stand for a person or a machine
CREATE TABLE auth.keys (
  id text PRIMARY KEY, user_id text REFERENCES auth.users ON DELETE CASCADE, machine_id text REFERENCES auth.machines ON DELETE CASCADE,
  name text NOT NULL DEFAULT '', hash text NOT NULL UNIQUE, shown text NOT NULL, scopes text[] NOT NULL DEFAULT '{}',
  org_id bigint REFERENCES auth.orgs ON DELETE CASCADE, created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz,
  last_used_at timestamptz, last_ip text, revoked_at timestamptz,
  CHECK ((user_id IS NULL) <> (machine_id IS NULL))
);
CREATE INDEX keys_user ON auth.keys (user_id) WHERE user_id IS NOT NULL;
CREATE INDEX keys_machine ON auth.keys (machine_id) WHERE machine_id IS NOT NULL;
CREATE INDEX keys_org ON auth.keys (org_id) WHERE org_id IS NOT NULL;

-- People whose data was handed over or erased. Nothing here says who they were
CREATE TABLE auth.data_requests (
  id text PRIMARY KEY, kind text NOT NULL CHECK (kind IN ('export', 'erase')), subject_id text NOT NULL, subject_hash text,
  requested_by text, result jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now()
);
