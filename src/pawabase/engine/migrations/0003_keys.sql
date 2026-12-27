ALTER TABLE pb.api_keys ADD COLUMN expires_at timestamptz, ADD COLUMN allowed_ips text[] NOT NULL DEFAULT '{}', ADD COLUMN allowed_routes text[] NOT NULL DEFAULT '{}',
  ADD COLUMN scopes text[] NOT NULL DEFAULT '{}',
  ADD COLUMN last_used_at timestamptz, ADD COLUMN use_count bigint NOT NULL DEFAULT 0;
