#!/bin/sh
# One database and one role per service: no service can read another's tables. Runs once, when the volume is new.
set -eu
for svc in idhub tablo storage_api flowrun control ai realtime; do
  pass_var="$(echo "$svc" | tr a-z A-Z)_DB_PASSWORD"
  pass="$(eval echo "\${$pass_var}")"
  psql -v ON_ERROR_STOP=1 -p 24583 --username "$POSTGRES_USER" <<SQL
CREATE ROLE $svc LOGIN PASSWORD '$pass';
CREATE DATABASE $svc OWNER $svc;
REVOKE ALL ON DATABASE $svc FROM PUBLIC;
SQL
done
psql -v ON_ERROR_STOP=1 -p 24583 --username "$POSTGRES_USER" -d tablo -c "CREATE EXTENSION IF NOT EXISTS vector;"
psql -v ON_ERROR_STOP=1 -p 24583 --username "$POSTGRES_USER" -d tablo <<'SQL'
GRANT CONNECT ON DATABASE tablo TO flowrun, ai, realtime, control;
GRANT USAGE ON SCHEMA public TO flowrun, ai, realtime, control;
ALTER DEFAULT PRIVILEGES FOR ROLE tablo IN SCHEMA public GRANT SELECT ON TABLES TO flowrun, ai, realtime, control;
GRANT SELECT ON ALL TABLES IN SCHEMA public TO flowrun, ai, realtime, control;
SQL
psql -v ON_ERROR_STOP=1 -p 24583 --username "$POSTGRES_USER" -d ai -c "CREATE EXTENSION IF NOT EXISTS vector;"
