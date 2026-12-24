#!/bin/sh
# One database for the whole project, split into schemas. Runs once, when the volume is new.
#
#   public     the tables the project's users make (owned by tablo)
#   meta       what the project is made of: its policies and its data definitions (written by idhub and tablo, read by every service)
#   idhub      sign-in: users, sessions, keys, organisations
#   storage    buckets and share links
#   flows      flows, runs, schedules, webhooks, queues
#   control    mail, domains, activity, dashboards, secrets
#   realtime   channels and messages
#   logs       this project's requests, log lines, traces, errors and alerts (written by the logs service)
#
# studio is the one role that may read every schema, and only read: Studio uses it to let the project's owner browse the platform's own tables.
#
# Every service still has a role of its own and owns only its schema: it cannot read another's tables. A role's search_path starts at its own
# schema, then meta, then public, so a service names its own tables bare and reads shared ones with a schema prefix where it matters.
set -eu
PSQL="psql -v ON_ERROR_STOP=1 -p 24583 --username $POSTGRES_USER"

for svc in idhub tablo storage_api flowrun control realtime logs; do
  pass_var="$(echo "$svc" | tr a-z A-Z)_DB_PASSWORD"
  pass="$(eval echo "\${$pass_var}")"
  $PSQL <<SQL
CREATE ROLE $svc LOGIN PASSWORD '$pass';
SQL
done

# DB_EXTENSIONS: extensions the project asked for when it was made. Only these, all part of Postgres itself.
extensions=""
for name in $(echo "${DB_EXTENSIONS:-}" | tr ',' ' '); do
  case "$name" in
    citext|unaccent|hstore|ltree|pgcrypto|uuid-ossp|fuzzystrmatch|btree_gist|tablefunc) extensions="$extensions CREATE EXTENSION IF NOT EXISTS \"$name\" WITH SCHEMA public;" ;;
    *) echo "DB_EXTENSIONS: '$name' is not one Pawabase can add; skipped" >&2 ;;
  esac
done

# the read-only role Studio browses with (reads every schema, writes nothing: every transaction it opens is read-only)
studio_pass="${STUDIO_DB_PASSWORD:-}"
if [ -n "$studio_pass" ]; then
  $PSQL <<SQL
CREATE ROLE studio LOGIN PASSWORD '$studio_pass';
SQL
fi

$PSQL <<'SQL'
CREATE DATABASE pawabase;
REVOKE ALL ON DATABASE pawabase FROM PUBLIC;
GRANT CONNECT ON DATABASE pawabase TO idhub, tablo, storage_api, flowrun, control, realtime, logs;
DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'studio') THEN GRANT CONNECT ON DATABASE pawabase TO studio; END IF; END $$;
GRANT CREATE ON DATABASE pawabase TO idhub, tablo;  -- their models name the meta schema, and Postgres asks for this even when it exists
SQL

[ -z "$extensions" ] || $PSQL -d pawabase -c "$extensions"

$PSQL -d pawabase <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;  -- in public, so every role's search_path finds its types and operators
CREATE EXTENSION IF NOT EXISTS pg_trgm;  -- the same, for the logs service's message search

-- each service's own schema, owned by its role
CREATE SCHEMA idhub    AUTHORIZATION idhub;
CREATE SCHEMA storage  AUTHORIZATION storage_api;
CREATE SCHEMA flows    AUTHORIZATION flowrun;
CREATE SCHEMA control  AUTHORIZATION control;
CREATE SCHEMA realtime AUTHORIZATION realtime;
CREATE SCHEMA logs     AUTHORIZATION logs;

-- public holds the project's own tables: tablo makes them, the services that run flows, channels and mail may read them
ALTER SCHEMA public OWNER TO tablo;
GRANT USAGE ON SCHEMA public TO idhub, storage_api, flowrun, control, realtime, logs;
ALTER DEFAULT PRIVILEGES FOR ROLE tablo IN SCHEMA public GRANT SELECT ON TABLES TO flowrun, realtime, control;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO flowrun, realtime, control;

-- meta: idhub writes the policies, tablo writes the data definitions, everyone reads both
CREATE SCHEMA meta;
GRANT USAGE, CREATE ON SCHEMA meta TO idhub, tablo;
GRANT USAGE ON SCHEMA meta TO storage_api, flowrun, control, realtime;
ALTER DEFAULT PRIVILEGES FOR ROLE tablo IN SCHEMA meta GRANT SELECT ON TABLES TO idhub, storage_api, flowrun, control, realtime;
ALTER DEFAULT PRIVILEGES FOR ROLE idhub IN SCHEMA meta GRANT SELECT ON TABLES TO tablo, storage_api, flowrun, control, realtime;
ALTER DEFAULT PRIVILEGES FOR ROLE tablo IN SCHEMA meta GRANT USAGE, SELECT ON SEQUENCES TO idhub;
ALTER DEFAULT PRIVILEGES FOR ROLE idhub IN SCHEMA meta GRANT USAGE, SELECT ON SEQUENCES TO tablo;

-- studio: read every table in every schema, present and future, and never write
DO $$ BEGIN IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'studio') THEN
  GRANT pg_read_all_data TO studio;
  ALTER ROLE studio IN DATABASE pawabase SET default_transaction_read_only = on;
  ALTER ROLE studio IN DATABASE pawabase SET search_path = public, meta;
END IF; END $$;

-- schema changes announce themselves: after any CREATE, ALTER or DROP the database sends "pb_schema" with what changed (tablo listens; nothing polls)
CREATE OR REPLACE FUNCTION public.pb_ddl_notify() RETURNS event_trigger LANGUAGE plpgsql AS $fn$
DECLARE r record; objects jsonb := '[]'::jsonb;
BEGIN
  IF tg_event = 'sql_drop' THEN
    FOR r IN SELECT object_type AS kind, object_identity AS identity FROM pg_event_trigger_dropped_objects() WHERE NOT is_temporary LOOP objects := objects || jsonb_build_array(jsonb_build_array(r.kind, r.identity)); END LOOP;
  ELSE
    FOR r IN SELECT object_type AS kind, object_identity AS identity FROM pg_event_trigger_ddl_commands() LOOP objects := objects || jsonb_build_array(jsonb_build_array(r.kind, r.identity)); END LOOP;
  END IF;
  IF jsonb_array_length(objects) > 0 THEN
    PERFORM pg_notify('pb_schema', CASE WHEN length(objects::text) < 7000 THEN jsonb_build_object('tag', tg_tag, 'objects', objects)::text ELSE jsonb_build_object('tag', tg_tag, 'objects', jsonb_build_array(jsonb_build_array('many', 'many')))::text END);
  END IF;
END $fn$;
DROP EVENT TRIGGER IF EXISTS pb_ddl_end;
CREATE EVENT TRIGGER pb_ddl_end ON ddl_command_end EXECUTE FUNCTION public.pb_ddl_notify();
DROP EVENT TRIGGER IF EXISTS pb_ddl_drop;
CREATE EVENT TRIGGER pb_ddl_drop ON sql_drop EXECUTE FUNCTION public.pb_ddl_notify();

-- where each role looks first
ALTER ROLE tablo       IN DATABASE pawabase SET search_path = public, meta;
ALTER ROLE idhub       IN DATABASE pawabase SET search_path = idhub, meta, public;
ALTER ROLE storage_api IN DATABASE pawabase SET search_path = storage, meta, public;
ALTER ROLE flowrun     IN DATABASE pawabase SET search_path = flows, meta, public;
ALTER ROLE control     IN DATABASE pawabase SET search_path = control, meta, public;
ALTER ROLE realtime    IN DATABASE pawabase SET search_path = realtime, meta, public;
ALTER ROLE logs        IN DATABASE pawabase SET search_path = logs, public;
ALTER ROLE logs        IN DATABASE pawabase SET log_min_duration_statement = -1;  -- the logs service's own writes are never logged, or the log would feed itself
ALTER ROLE logs        IN DATABASE pawabase SET log_statement = 'none';
SQL
