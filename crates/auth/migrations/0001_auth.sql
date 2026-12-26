CREATE SCHEMA IF NOT EXISTS auth;
REVOKE ALL ON SCHEMA auth FROM PUBLIC;

CREATE TABLE auth.settings (one boolean PRIMARY KEY DEFAULT true CHECK (one), value jsonb NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());

CREATE TABLE auth.users (
  id text PRIMARY KEY, email text, username text NOT NULL, name text NOT NULL DEFAULT '', avatar_url text,
  password text, password_changed_at timestamptz, email_verified_at timestamptz,
  user_metadata jsonb NOT NULL DEFAULT '{}', app_metadata jsonb NOT NULL DEFAULT '{}',
  anonymous boolean NOT NULL DEFAULT false, blocked_at timestamptz,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(), last_sign_in_at timestamptz,
  CHECK (anonymous OR email IS NOT NULL)
);
CREATE UNIQUE INDEX users_email ON auth.users (lower(email));
CREATE UNIQUE INDEX users_username ON auth.users (lower(username));
CREATE INDEX users_recent ON auth.users (created_at DESC, id);
CREATE INDEX users_guests ON auth.users (created_at) WHERE anonymous;

CREATE TABLE auth.identities (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, user_id text NOT NULL REFERENCES auth.users ON DELETE CASCADE,
  provider text NOT NULL, subject text NOT NULL, email text, created_at timestamptz NOT NULL DEFAULT now(), last_sign_in_at timestamptz,
  UNIQUE (provider, subject)
);
CREATE INDEX identities_user ON auth.identities (user_id);

CREATE TABLE auth.roles (key text PRIMARY KEY, name text NOT NULL, permissions text[] NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now());
CREATE TABLE auth.user_roles (user_id text NOT NULL REFERENCES auth.users ON DELETE CASCADE, role text NOT NULL REFERENCES auth.roles ON DELETE CASCADE, PRIMARY KEY (user_id, role));
CREATE INDEX user_roles_role ON auth.user_roles (role);

CREATE TABLE auth.orgs (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, slug text NOT NULL UNIQUE, name text NOT NULL,
  metadata jsonb NOT NULL DEFAULT '{}', app_metadata jsonb NOT NULL DEFAULT '{}', created_by text REFERENCES auth.users ON DELETE SET NULL,
  require_mfa boolean NOT NULL DEFAULT false, max_members int, suspended_at timestamptz, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX orgs_creator ON auth.orgs (created_by);
CREATE TABLE auth.org_members (
  org_id bigint NOT NULL REFERENCES auth.orgs ON DELETE CASCADE, user_id text NOT NULL REFERENCES auth.users ON DELETE CASCADE,
  role text NOT NULL, joined_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (org_id, user_id)
);
CREATE INDEX org_members_user ON auth.org_members (user_id);
CREATE TABLE auth.org_roles (
  org_id bigint NOT NULL REFERENCES auth.orgs ON DELETE CASCADE, key text NOT NULL, name text NOT NULL, description text NOT NULL DEFAULT '',
  permissions text[] NOT NULL DEFAULT '{}', PRIMARY KEY (org_id, key)
);
CREATE TABLE auth.org_teams (
  org_id bigint NOT NULL REFERENCES auth.orgs ON DELETE CASCADE, slug text NOT NULL, name text NOT NULL, description text NOT NULL DEFAULT '', role text,
  created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (org_id, slug)
);
-- Leaving the organization leaves its teams
CREATE TABLE auth.org_team_members (
  org_id bigint NOT NULL, team text NOT NULL, user_id text NOT NULL, PRIMARY KEY (org_id, team, user_id),
  FOREIGN KEY (org_id, team) REFERENCES auth.org_teams ON DELETE CASCADE, FOREIGN KEY (org_id, user_id) REFERENCES auth.org_members ON DELETE CASCADE
);
CREATE INDEX org_team_members_user ON auth.org_team_members (org_id, user_id);
CREATE TABLE auth.org_invitations (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, org_id bigint NOT NULL REFERENCES auth.orgs ON DELETE CASCADE, email text NOT NULL, role text NOT NULL,
  hash text UNIQUE, invited_by text, created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL, accepted_at timestamptz, revoked_at timestamptz
);
CREATE UNIQUE INDEX org_invitations_open ON auth.org_invitations (org_id, lower(email)) WHERE accepted_at IS NULL AND revoked_at IS NULL;
CREATE INDEX org_invitations_old ON auth.org_invitations (expires_at);
CREATE TABLE auth.org_audit (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, org_id bigint NOT NULL REFERENCES auth.orgs ON DELETE CASCADE, action text NOT NULL,
  actor text, actor_email text, target text, data jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX org_audit_org ON auth.org_audit (org_id, id DESC);
CREATE INDEX org_audit_old ON auth.org_audit (created_at);

CREATE TABLE auth.sessions (
  id text PRIMARY KEY, user_id text NOT NULL REFERENCES auth.users ON DELETE CASCADE, method text NOT NULL, aal text NOT NULL,
  org_id bigint REFERENCES auth.orgs ON DELETE SET NULL, ip text, user_agent text, created_at timestamptz NOT NULL DEFAULT now(),
  refreshed_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL, ended_at timestamptz,
  token_until timestamptz NOT NULL    -- when the last token made for it runs out
);
CREATE INDEX sessions_user ON auth.sessions (user_id, created_at DESC);
CREATE INDEX sessions_old ON auth.sessions (expires_at);
CREATE INDEX sessions_ended ON auth.sessions (ended_at) WHERE ended_at IS NOT NULL;
CREATE INDEX sessions_org ON auth.sessions (org_id) WHERE org_id IS NOT NULL;
-- Used ones stay for a month: one that comes back was stolen
CREATE TABLE auth.refresh_tokens (hash text PRIMARY KEY, session_id text NOT NULL REFERENCES auth.sessions ON DELETE CASCADE, created_at timestamptz NOT NULL DEFAULT now(), used_at timestamptz);
CREATE INDEX refresh_tokens_session ON auth.refresh_tokens (session_id);
CREATE INDEX refresh_tokens_old ON auth.refresh_tokens (used_at) WHERE used_at IS NOT NULL;

-- Everything that works once: links, codes, the second step of a sign-in, a passkey's challenge, a trip to a provider
CREATE TABLE auth.codes (
  id text PRIMARY KEY, purpose text NOT NULL, hash text, user_id text REFERENCES auth.users ON DELETE CASCADE, email text,
  data jsonb NOT NULL DEFAULT '{}', attempts int NOT NULL DEFAULT 0, created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL, used_at timestamptz
);
CREATE INDEX codes_hash ON auth.codes (hash, purpose);
CREATE INDEX codes_email ON auth.codes (email, purpose) WHERE used_at IS NULL;
CREATE INDEX codes_user ON auth.codes (user_id);
CREATE INDEX codes_old ON auth.codes (expires_at);

CREATE TABLE auth.mfa_factors (
  id text PRIMARY KEY, user_id text NOT NULL REFERENCES auth.users ON DELETE CASCADE, kind text NOT NULL CHECK (kind IN ('totp', 'email')), sealed bytea,
  last_step bigint NOT NULL DEFAULT 0, created_at timestamptz NOT NULL DEFAULT now(), confirmed_at timestamptz
);
CREATE INDEX mfa_factors_user ON auth.mfa_factors (user_id);
CREATE UNIQUE INDEX mfa_factors_one ON auth.mfa_factors (user_id, kind) WHERE confirmed_at IS NOT NULL;
CREATE TABLE auth.recovery_codes (user_id text NOT NULL REFERENCES auth.users ON DELETE CASCADE, hash text NOT NULL, used_at timestamptz, PRIMARY KEY (user_id, hash));

CREATE TABLE auth.passkeys (
  id text PRIMARY KEY, user_id text NOT NULL REFERENCES auth.users ON DELETE CASCADE, credential_id text NOT NULL UNIQUE, credential jsonb NOT NULL, name text NOT NULL,
  device_type text NOT NULL, backed_up boolean NOT NULL, transports text[] NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now(), last_used_at timestamptz
);
CREATE INDEX passkeys_user ON auth.passkeys (user_id);

CREATE TABLE auth.history (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, user_id text, email text, kind text NOT NULL, method text NOT NULL DEFAULT '', success boolean NOT NULL DEFAULT true,
  reason text, ip text, user_agent text, at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX history_user ON auth.history (user_id, id DESC);
CREATE INDEX history_kind ON auth.history (kind, id DESC);
CREATE INDEX history_old ON auth.history (at);

CREATE TABLE auth.providers (
  name text PRIMARY KEY, client_id text NOT NULL, sealed bytea, enabled boolean NOT NULL DEFAULT true, scopes text[] NOT NULL DEFAULT '{}',
  options jsonb NOT NULL DEFAULT '{}', updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE auth.templates (name text PRIMARY KEY, subject text NOT NULL, text text NOT NULL, html text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now());

-- Who may use Studio
CREATE TABLE auth.admins (id text PRIMARY KEY, email text NOT NULL, name text NOT NULL DEFAULT '', password text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(), last_sign_in_at timestamptz);
CREATE UNIQUE INDEX admins_email ON auth.admins (lower(email));
CREATE TABLE auth.admin_sessions (
  id text PRIMARY KEY, admin_id text NOT NULL REFERENCES auth.admins ON DELETE CASCADE, ip text, user_agent text, created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL
);
CREATE INDEX admin_sessions_admin ON auth.admin_sessions (admin_id);
