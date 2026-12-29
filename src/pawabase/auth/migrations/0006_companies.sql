-- Email domains an organization says are its own. A record in the domain's DNS proves it
CREATE TABLE auth.org_domains (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, org_id bigint NOT NULL REFERENCES auth.orgs ON DELETE CASCADE,
  domain text NOT NULL, token text NOT NULL, role text NOT NULL DEFAULT 'member',
  who_joins text NOT NULL DEFAULT 'suggest' CHECK (who_joins IN ('off', 'suggest', 'join')),
  verified_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(), UNIQUE (org_id, domain)
);
-- Many may say so, one can prove it
CREATE UNIQUE INDEX org_domains_proved ON auth.org_domains (domain) WHERE verified_at IS NOT NULL;

-- An organization's own sign-in. role_mapping is json and not jsonb: its order counts
CREATE TABLE auth.sso (
  name text PRIMARY KEY, org_id bigint NOT NULL UNIQUE REFERENCES auth.orgs ON DELETE CASCADE,
  issuer text NOT NULL DEFAULT '', client_id text NOT NULL DEFAULT '', sealed bytea, scopes text NOT NULL DEFAULT '', brand text NOT NULL DEFAULT '',
  enabled boolean NOT NULL DEFAULT false, required boolean NOT NULL DEFAULT false, trust_email boolean NOT NULL DEFAULT true,
  default_role text NOT NULL DEFAULT 'member', groups_attribute text NOT NULL DEFAULT '', role_mapping json NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now()
);
