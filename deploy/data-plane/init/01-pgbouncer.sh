#!/bin/sh
# PgBouncer authenticates clients by looking their role up in postgres.pg_shadow, so a new project's
# role works the moment it exists, with nothing to reload. Projects must not reach the shared databases.
set -e
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres <<SQL
CREATE ROLE pgbouncer LOGIN PASSWORD '$PGBOUNCER_PASSWORD';
CREATE OR REPLACE FUNCTION public.user_lookup(IN i_username text, OUT uname text, OUT phash text)
RETURNS record AS \$\$
  SELECT usename::text, passwd::text FROM pg_catalog.pg_shadow WHERE usename = i_username;
\$\$ LANGUAGE sql SECURITY DEFINER SET search_path = pg_catalog;
REVOKE ALL ON FUNCTION public.user_lookup(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.user_lookup(text) TO pgbouncer;
GRANT CONNECT ON DATABASE postgres TO pgbouncer;
REVOKE CONNECT ON DATABASE postgres FROM PUBLIC;
REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;
SQL
