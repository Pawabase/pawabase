CREATE SCHEMA tablo;
CREATE TABLE tablo.saved_queries (id text PRIMARY KEY, name text NOT NULL, sql text NOT NULL, created_by text, created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now());
-- For fields that hold a vector. A Postgres without it works, without them
DO $$ BEGIN CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public; EXCEPTION WHEN OTHERS THEN RAISE NOTICE 'no vectors: %', SQLERRM; END $$;
DO $$ BEGIN CREATE EXTENSION IF NOT EXISTS citext WITH SCHEMA public; EXCEPTION WHEN OTHERS THEN RAISE NOTICE 'no citext: %', SQLERRM; END $$;
