-- webhooks go by a name of their own and carry headers; incoming ones can be turned off and say how their sender signs
ALTER TABLE fn.endpoints ADD COLUMN name text, ADD COLUMN header_names text[] NOT NULL DEFAULT '{}', ADD COLUMN headers bytea;
UPDATE fn.endpoints SET name = lower(id);
ALTER TABLE fn.endpoints ALTER COLUMN name SET NOT NULL;
CREATE UNIQUE INDEX endpoints_name ON fn.endpoints (name);
ALTER TABLE fn.sources ADD COLUMN enabled boolean NOT NULL DEFAULT true, ADD COLUMN options jsonb NOT NULL DEFAULT '{}';
-- every try of a function is kept, not only the last
ALTER TABLE fn.tries ADD COLUMN logs jsonb;
CREATE INDEX jobs_received ON pb.jobs ((payload->>'received')) WHERE payload ? 'received';
