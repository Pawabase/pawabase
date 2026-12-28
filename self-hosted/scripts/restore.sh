#!/bin/bash
# restore.sh NAME. Runs inside the restore container, with Pawabase stopped.
set -euo pipefail
from="/backups/$1"
[ -f "$from/checksums" ] || { echo "no complete backup called $1" >&2; exit 1; }
(cd "$from" && sha256sum --quiet -c checksums)

dropdb --if-exists --force pawabase
createdb pawabase
# Roles belong to the server, not to the database, so a new server does not have this one yet.
psql -q -v ON_ERROR_STOP=1 -d pawabase <<'SQL'
DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'pawabase_sql') THEN
  CREATE ROLE pawabase_sql NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE; END IF; END $$;
GRANT pawabase_sql TO CURRENT_USER;
SQL
pg_restore --exit-on-error --dbname=pawabase "$from/database.dump"

find /data -mindepth 1 -delete
tar -C /data --numeric-owner -xzpf "$from/files.tar.gz"
echo "restored $1"
