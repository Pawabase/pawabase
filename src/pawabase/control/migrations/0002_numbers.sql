ALTER TABLE control.requests ADD COLUMN route text, ADD COLUMN country text, ADD COLUMN key_id text, ADD COLUMN role text, ADD COLUMN user_id text, ADD COLUMN notes jsonb, ADD COLUMN us int NOT NULL DEFAULT 0, ADD COLUMN bytes_in bigint NOT NULL DEFAULT 0, ADD COLUMN bytes_out bigint NOT NULL DEFAULT 0;
CREATE INDEX requests_user ON control.requests (user_id, id DESC) WHERE user_id IS NOT NULL;
CREATE INDEX requests_request ON control.requests (request);

-- One line a part wrote, or one thing that was done
CREATE TABLE control.lines (
  id bigserial PRIMARY KEY, ts timestamptz NOT NULL, source text NOT NULL, level text NOT NULL, message text NOT NULL, request_id text, user_id text, role text, action text, fields jsonb
);
CREATE INDEX lines_ts ON control.lines (ts DESC, id DESC);
CREATE INDEX lines_request ON control.lines (request_id) WHERE request_id IS NOT NULL;

CREATE FUNCTION control.plus(a bigint[], b bigint[]) RETURNS bigint[] LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$ SELECT array_agg(coalesce(x, 0) + coalesce(y, 0) ORDER BY n) FROM unnest(a, b) WITH ORDINALITY u(x, y, n) $$;
-- Counts of everything, also of what the list of requests left out: a minute at a time by part, five by route, address, country and so on
CREATE TABLE control.sums (
  bucket timestamptz NOT NULL, service text NOT NULL, cls smallint NOT NULL, n bigint NOT NULL, dur_us bigint NOT NULL, bytes_in bigint NOT NULL, bytes_out bigint NOT NULL, lat bigint[] NOT NULL, PRIMARY KEY (bucket, service, cls)
);
CREATE TABLE control.dims (
  bucket timestamptz NOT NULL, dim text NOT NULL, name text NOT NULL, n bigint NOT NULL, dur_us bigint NOT NULL, bytes_in bigint NOT NULL, bytes_out bigint NOT NULL, lat bigint[] NOT NULL, e4 bigint NOT NULL, e5 bigint NOT NULL, PRIMARY KEY (dim, bucket, name)
);
CREATE INDEX dims_old ON control.dims (bucket);
CREATE TABLE control.metrics (ts timestamptz NOT NULL, source text NOT NULL, name text NOT NULL, value double precision NOT NULL);
CREATE INDEX metrics_name ON control.metrics (name, ts DESC);
CREATE INDEX metrics_ts ON control.metrics (ts);
CREATE TABLE control.error_groups (
  id bigserial PRIMARY KEY, fingerprint text NOT NULL UNIQUE, kind text NOT NULL, title text NOT NULL, service text NOT NULL, status text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'resolved', 'ignored')),
  n bigint NOT NULL, first_seen timestamptz NOT NULL, last_seen timestamptz NOT NULL, resolved_at timestamptz, regressed_at timestamptz, sample jsonb NOT NULL DEFAULT '{}', created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX error_groups_seen ON control.error_groups (status, last_seen DESC);
CREATE TABLE control.error_hours (group_id bigint NOT NULL REFERENCES control.error_groups ON DELETE CASCADE, bucket timestamptz NOT NULL, n bigint NOT NULL, PRIMARY KEY (group_id, bucket));
CREATE TABLE control.detections (
  id bigserial PRIMARY KEY, kind text NOT NULL, subject text NOT NULL DEFAULT '', severity text NOT NULL, title text NOT NULL, opened_at timestamptz NOT NULL DEFAULT now(), last_seen timestamptz NOT NULL DEFAULT now(), closed_at timestamptz
);
CREATE UNIQUE INDEX detections_open ON control.detections (kind, subject) WHERE closed_at IS NULL;
