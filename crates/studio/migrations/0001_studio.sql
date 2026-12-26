-- What Studio keeps that no other part does: how a table was described, and every change made to one.
CREATE SCHEMA studio;
REVOKE ALL ON SCHEMA studio FROM PUBLIC;
CREATE TABLE studio.kept (
  kind text NOT NULL, name text NOT NULL, id text NOT NULL, body jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (kind, name)
);
CREATE TABLE studio.changes (
  id text PRIMARY KEY, resource text NOT NULL, number int NOT NULL, kind text NOT NULL, status text NOT NULL DEFAULT 'applied', source text NOT NULL DEFAULT 'studio', summary text NOT NULL,
  changes jsonb NOT NULL, before jsonb, after jsonb, parked text[] NOT NULL DEFAULT '{}', actor text, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX changes_of ON studio.changes (resource, number DESC);
-- Columns and tables that were removed, until someone removes them for good.
CREATE SCHEMA parked;
REVOKE ALL ON SCHEMA parked FROM PUBLIC;
-- Ids that sort by time.
CREATE FUNCTION studio.ulid() RETURNS text LANGUAGE plpgsql VOLATILE SET search_path = pg_catalog AS $$
DECLARE
  letters text := '0123456789ABCDEFGHJKMNPQRSTVWXYZ';
  ms bigint := floor(extract(epoch FROM clock_timestamp()) * 1000); random bytea := uuid_send(gen_random_uuid()) || uuid_send(gen_random_uuid());
  made text := '';
BEGIN
  FOR i IN REVERSE 9..0 LOOP made := made || substr(letters, (((ms >> (i * 5)) & 31) + 1)::int, 1); END LOOP;
  -- bytes 6 and 8 of a uuid are not all random
  FOR i IN 0..15 LOOP made := made || substr(letters, (get_byte(random, CASE WHEN i < 6 THEN i ELSE i + 10 END) & 31) + 1, 1); END LOOP;
  RETURN made;
END $$;
CREATE FUNCTION studio.touch() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN NEW.updated_at := now(); RETURN NEW; END $$;
