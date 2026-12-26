CREATE SCHEMA tablo;
CREATE TABLE tablo.saved_queries (id text PRIMARY KEY, name text NOT NULL, sql text NOT NULL, created_by text, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());
