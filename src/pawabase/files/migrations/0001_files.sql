CREATE SCHEMA files;
REVOKE ALL ON SCHEMA files FROM PUBLIC;

-- A policy that is null: `list` follows `read`, `delete` follows `write`, and `read` and `write` are then for secret keys only
CREATE TABLE files.buckets (
  name text PRIMARY KEY, public boolean NOT NULL DEFAULT false, "read" jsonb, "write" jsonb, "delete" jsonb, list jsonb,
  max_size bigint, types text[] NOT NULL DEFAULT '{}', cache_seconds int NOT NULL DEFAULT 0, description text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
);
-- `blob` names the bytes in the store. They never change: a replaced file has another blob, and a copy shares one.
CREATE TABLE files.objects (
  bucket text NOT NULL REFERENCES files.buckets (name), name text COLLATE "C" NOT NULL,
  folder text GENERATED ALWAYS AS (CASE WHEN strpos(name, '/') > 0 THEN split_part(name, '/', 1) ELSE '' END) STORED,
  blob text NOT NULL, owner_id text, size bigint NOT NULL, content_type text NOT NULL, etag text NOT NULL, metadata jsonb NOT NULL DEFAULT '{}',
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (bucket, name)
);
CREATE INDEX objects_blob ON files.objects (blob);
-- Bytes no file points to: on their way in (`arriving`), or let go of. What is past `due` is removed from the store.
CREATE TABLE files.loose (blob text PRIMARY KEY, arriving boolean NOT NULL, due timestamptz NOT NULL);
CREATE INDEX loose_due ON files.loose (due);

CREATE TABLE files.shares (
  id text PRIMARY KEY, bucket text NOT NULL, name text COLLATE "C" NOT NULL, hash text NOT NULL UNIQUE, permissions text NOT NULL CHECK (permissions IN ('view', 'download', 'both')),
  label text NOT NULL DEFAULT '', created_by text, created_at timestamptz NOT NULL DEFAULT now(), expires_at timestamptz NOT NULL, revoked_at timestamptz,
  hits bigint NOT NULL DEFAULT 0, last_used_at timestamptz,
  FOREIGN KEY (bucket, name) REFERENCES files.objects (bucket, name) ON DELETE CASCADE
);
CREATE INDEX shares_of ON files.shares (bucket, name);
