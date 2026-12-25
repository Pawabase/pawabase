#!/bin/sh
# PgBouncer for the instance's one database. Builds its config and user list from the same passwords the database was made with, then runs it.
# Transaction pooling: a service holds a database connection only while a transaction runs, so many client connections share POOL_SIZE real ones.
set -eu
DIR=/tmp/pgbouncer
mkdir -p "$DIR"
: > "$DIR/userlist.txt"
for svc in idhub tablo storage_api flowrun control realtime mail logs studio; do
  var="$(echo "$svc" | tr a-z A-Z)_DB_PASSWORD"
  pass="$(eval echo "\${$var:-}")"
  [ -n "$pass" ] && printf '"%s" "%s"\n' "$svc" "$pass" >> "$DIR/userlist.txt"
done
cat > "$DIR/pgbouncer.ini" <<INI
[databases]
pawabase = host=db port=24583 dbname=pawabase

[pgbouncer]
listen_addr = 0.0.0.0
listen_port = 6432
unix_socket_dir =
auth_type = scram-sha-256
auth_file = $DIR/userlist.txt
pool_mode = transaction
max_client_conn = ${MAX_CLIENT_CONN:-80000}
default_pool_size = ${POOL_SIZE:-80}
min_pool_size = 1
reserve_pool_size = 20
reserve_pool_timeout = 3
max_db_connections = ${MAX_DB_CONNECTIONS:-300}
max_prepared_statements = 200
server_idle_timeout = 60
query_wait_timeout = 30
ignore_startup_parameters = extra_float_digits,application_name,search_path,options
admin_users = pgbouncer_admin
stats_users = pgbouncer_admin
logfile = /var/log/pgbouncer/pgbouncer.log
log_connections = 0
log_disconnections = 0
log_pooler_errors = 1
stats_period = 15
verbose = 0
INI
exec pgbouncer "$DIR/pgbouncer.ini"
