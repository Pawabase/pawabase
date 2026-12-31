-- What is set about a table belongs to that table, not to whichever has its name. `oid` is Postgres's own number for it, which stays when it is renamed and is
-- never given to another. `columns` is what its columns were called when we last looked, by their number, so that a renamed one can be told from a new one.
-- `off`: somebody took it out of the API.
ALTER TABLE pb.tables ADD COLUMN oid oid, ADD COLUMN columns jsonb, ADD COLUMN off boolean NOT NULL DEFAULT false;

-- The project's tables as they are now
CREATE VIEW pb.present AS
SELECT c.oid, c.relname::text AS name,
  (SELECT coalesce(jsonb_object_agg(a.attnum::text, a.attname), '{}') FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped) AS columns,
  EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e') AS of_extension
FROM pg_class c WHERE c.relnamespace = to_regnamespace('public') AND c.relkind IN ('r', 'p') AND NOT c.relispartition;

-- Which database this is. The numbers are another's after it was restored from a backup, and then this says something else, too
CREATE FUNCTION pb.place() RETURNS text LANGUAGE plpgsql STABLE AS $$
DECLARE server text := '';
BEGIN
  -- not everyone who owns a database may ask
  BEGIN SELECT system_identifier::text INTO server FROM pg_control_system(); EXCEPTION WHEN OTHERS THEN NULL; END;
  RETURN concat_ws(':', server, (SELECT oid FROM pg_database WHERE datname = current_database()), 'pb.tables'::regclass::oid);
END $$;
