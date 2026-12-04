#!/bin/sh
# Renders pgbouncer.ini and userlist.txt from environment variables, then runs PgBouncer in the foreground.
#
# Used by the `pgbouncer` service of docker-compose.yml and docker-compose.dev.yml (image edoburu/pgbouncer, entrypoint replaced by this
# file). Everything is PGBOUNCER_*; every value has a default, and only the database host, user and password are required.
# See deploy/pgbouncer/README.md for what each setting is for and how to size them.
set -eu

CONF=/etc/pgbouncer
mkdir -p "$CONF"

: "${PGBOUNCER_DB_HOST:?PGBOUNCER_DB_HOST is required: the Postgres server PgBouncer connects to}"
: "${PGBOUNCER_DB_USER:?PGBOUNCER_DB_USER is required}"
: "${PGBOUNCER_DB_PASSWORD:?PGBOUNCER_DB_PASSWORD is required}"

# Clients (the Pawabase server, its workers and its scheduler) connect as this user with this password; PgBouncer connects to Postgres
# as the same user. One user keeps the setup small; production cells use auth_query instead (deploy/data-plane/docker-compose.yml).
printf '"%s" "%s"\n' "$PGBOUNCER_DB_USER" "$PGBOUNCER_DB_PASSWORD" > "$CONF/userlist.txt"

cat > "$CONF/pgbouncer.ini" <<EOF
[databases]
* = host=${PGBOUNCER_DB_HOST} port=${PGBOUNCER_DB_PORT:-5432}${PGBOUNCER_DB_NAME:+ dbname=${PGBOUNCER_DB_NAME}}

[pgbouncer]
listen_addr = 0.0.0.0
listen_port = ${PGBOUNCER_LISTEN_PORT:-6432}
unix_socket_dir =
auth_type = ${PGBOUNCER_AUTH_TYPE:-scram-sha-256}
auth_file = $CONF/userlist.txt

; transaction pooling: a server connection is lent for one transaction, so a few dozen of them serve thousands of clients
pool_mode = ${PGBOUNCER_POOL_MODE:-transaction}
max_client_conn = ${PGBOUNCER_MAX_CLIENT_CONN:-2000}
; the connection budget: at most this many connections to Postgres per database (and user). Keep processes' total below
; Postgres's max_connections, with room for the migrations, the worker, the scheduler and administration.
default_pool_size = ${PGBOUNCER_DEFAULT_POOL_SIZE:-20}
max_db_connections = ${PGBOUNCER_MAX_DB_CONNECTIONS:-0}
min_pool_size = ${PGBOUNCER_MIN_POOL_SIZE:-0}
reserve_pool_size = ${PGBOUNCER_RESERVE_POOL_SIZE:-5}
reserve_pool_timeout = ${PGBOUNCER_RESERVE_POOL_TIMEOUT:-3}

; a client that finds every server connection busy waits this long, then gets an error: bounded, not for ever
query_wait_timeout = ${PGBOUNCER_QUERY_WAIT_TIMEOUT:-30}
client_login_timeout = ${PGBOUNCER_CLIENT_LOGIN_TIMEOUT:-15}
server_connect_timeout = ${PGBOUNCER_SERVER_CONNECT_TIMEOUT:-10}
server_idle_timeout = ${PGBOUNCER_SERVER_IDLE_TIMEOUT:-300}
server_lifetime = ${PGBOUNCER_SERVER_LIFETIME:-3600}
idle_transaction_timeout = ${PGBOUNCER_IDLE_TRANSACTION_TIMEOUT:-60}

; prepared statements: 0 keeps them off in transaction mode (the app then sets db_statement_cache_size=0). A number lets PgBouncer
; (1.21 and later) track the protocol-level named statements asyncpg uses, so the app keeps its statement cache.
max_prepared_statements = ${PGBOUNCER_MAX_PREPARED_STATEMENTS:-0}

; Pawabase keeps each environment in its own schema, chosen with the connection's search_path. PgBouncer must remember it per client
; and apply it to whichever server connection it lends, or a query would run in the wrong schema.
ignore_startup_parameters = ${PGBOUNCER_IGNORE_STARTUP_PARAMETERS:-extra_float_digits,options}
track_extra_parameters = ${PGBOUNCER_TRACK_EXTRA_PARAMETERS:-IntervalStyle,search_path}

; the admin console (SHOW POOLS, SHOW STATS), for Pawabase's connection metrics and for operators
admin_users = ${PGBOUNCER_ADMIN_USERS:-$PGBOUNCER_DB_USER}
stats_users = ${PGBOUNCER_STATS_USERS:-$PGBOUNCER_DB_USER}
log_connections = ${PGBOUNCER_LOG_CONNECTIONS:-0}
log_disconnections = ${PGBOUNCER_LOG_DISCONNECTIONS:-0}
log_pooler_errors = 1
stats_period = ${PGBOUNCER_STATS_PERIOD:-60}
EOF

echo "pgbouncer: ${PGBOUNCER_POOL_MODE:-transaction} pooling, ${PGBOUNCER_DEFAULT_POOL_SIZE:-20} server connections per database to ${PGBOUNCER_DB_HOST}"
exec pgbouncer "$CONF/pgbouncer.ini"
