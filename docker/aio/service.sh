#!/bin/bash
# Starts one part of the all-in-one container with the environment compose.yml would give it (same names, same values), but pointed at the
# database directly (there is no PgBouncer here) and at localhost. Waits for what the part needs first.
set -euo pipefail
. /data/.env
PUBLIC_URL="${PUBLIC_URL_OVERRIDE:-${PUBLIC_URL:-http://localhost}}"
DB="db:24583"; REDIS="redis://:${REDIS_PASSWORD}@cache:22917/0"
UV="--host 0.0.0.0 --loop uvloop --http httptools --backlog 4096 --timeout-keep-alive 65 --no-access-log"   # the gateway logs every request
wait_for() { until (exec 3<>/dev/tcp/127.0.0.1/"$1") 2>/dev/null; do sleep 1; done; }
is_off() { case ",${PAWABASE_OFF:-}," in *",$1,"*) return 0 ;; esac; return 1; }
url_of() { is_off "$1" || echo "http://$1:$2"; }   # nothing for a part that is left out
on_sqlite() { [ "${PAWABASE_DB:-postgres}" = sqlite ]; }
address() {   # $1: a role, $2: its password
  if on_sqlite; then echo "sqlite:///data/sqlite"; else echo "postgres://$1:$2@$DB/pawabase"; fi
}
common() {   # $1: how many processes (profile.sh decides)
  export WEB_CONCURRENCY="${1:-1}" LOGS_URL=http://logs:44219 LOGS_TOKEN LOGS_PROJECT="${PROJECT_REF:-local}" EDGE_PUBLIC_KEYS
  on_sqlite || wait_for 24583
  wait_for 22917
}
run_py() { cd "/srv/apps/$1"; shift; exec "$@"; }


# What each service is told, the same whether it runs alone or with the others.
env_idhub() {
  export IDHUB_DATABASE_URL="$(address idhub "${IDHUB_DB_PASSWORD}")" IDHUB_REDIS_URL="$REDIS" IDHUB_GENERATE_SCHEMAS=true \
    IDHUB_SECRET="$INSTANCE_SECRET" IDHUB_ADMIN_TOKEN="$ADMIN_TOKEN" IDHUB_PUBLIC_URL="$PUBLIC_URL" IDHUB_EDGE_PUBLIC_KEYS="$EDGE_PUBLIC_KEYS" \
    IDHUB_CONTROL_URL=http://control:31748 IDHUB_CONTROL_KEY="$IDHUB_SERVICE_KEY" IDHUB_STORAGE_URL=http://storage_api:35219 IDHUB_STORAGE_KEY="$IDHUB_SERVICE_KEY" \
    IDHUB_PROJECT_REF="${PROJECT_REF:-local}" IDHUB_SIGNUP_ENABLED="${SIGNUP_ENABLED:-true}" \
    IDHUB_SMTP_HOST="${AUTH_SMTP_HOST:-}" IDHUB_SMTP_PORT="${AUTH_SMTP_PORT:-587}" IDHUB_SMTP_USERNAME="${AUTH_SMTP_USERNAME:-}" \
    IDHUB_SMTP_PASSWORD="${AUTH_SMTP_PASSWORD:-}" IDHUB_SENDLY_KEY="${AUTH_SENDLY_KEY:-}" IDHUB_MAIL_FROM="${AUTH_MAIL_FROM:-}" \
    IDHUB_MAIL_REPLY_TO="${AUTH_MAIL_REPLY_TO:-}" IDHUB_MAIL_PER_HOUR="${AUTH_MAIL_PER_HOUR:-0}" IDHUB_MAIL_PER_MONTH="${AUTH_MAIL_PER_MONTH:-0}"
}
env_tablo() {
  export TABLO_DATABASE_URL="$(address tablo "${TABLO_DB_PASSWORD}")" TABLO_STUDIO_DATABASE_URL="$(address studio "${STUDIO_DB_PASSWORD:-$POSTGRES_PASSWORD}")" \
    TABLO_LISTEN_URL="$(address tablo "${TABLO_DB_PASSWORD}")" TABLO_GENERATE_SCHEMAS=true TABLO_REDIS_URL="$REDIS" \
    TABLO_IDHUB_URL=http://idhub:38471 TABLO_ISSUER="$PUBLIC_URL" TABLO_SERVICE_KEY="$TABLO_SERVICE_KEY" TABLO_OFF="${PAWABASE_OFF:-}"
}
env_storage_api() {
  export STORAGE_API_DATABASE_URL="$(address storage_api "${STORAGE_API_DB_PASSWORD}")" STORAGE_API_GENERATE_SCHEMAS=true STORAGE_API_REDIS_URL="$REDIS" \
    STORAGE_API_IDHUB_URL=http://idhub:38471 STORAGE_API_PUBLIC_URL="$PUBLIC_URL" STORAGE_API_SERVICE_KEY="$STORAGE_API_SERVICE_KEY" STORAGE_API_SECRET \
    STORAGE_API_S3_ENDPOINT="${OBJECTS_ENDPOINT:-}" STORAGE_API_S3_PUBLIC_ENDPOINT="${OBJECTS_ENDPOINT:-}" STORAGE_API_S3_REGION="${OBJECTS_REGION:-us-east-1}" \
    STORAGE_API_S3_BUCKET="${OBJECTS_BUCKET:-pawabase}" STORAGE_API_S3_ACCESS_KEY="${OBJECTS_ACCESS_KEY:-}" STORAGE_API_S3_SECRET_KEY="${OBJECTS_SECRET_KEY:-}" \
    STORAGE_API_S3_ROLE_ARN="${FILES_ROLE_ARN:-}" STORAGE_API_S3_WEB_IDENTITY_TOKEN="${FILES_TOKEN:-}" STORAGE_API_S3_PREFIX="${FILES_PREFIX:-${PROJECT_REF:-local}/}"
}
env_realtime() {
  export REALTIME_DATABASE_URL="$(address realtime "${REALTIME_DB_PASSWORD}")" REALTIME_GENERATE_SCHEMAS=true REALTIME_REDIS_URL="$REDIS" \
    REALTIME_IDHUB_URL=http://idhub:38471 REALTIME_DATA_URL="$(address realtime "${REALTIME_DB_PASSWORD}")" REALTIME_SERVICE_KEY="$REALTIME_SERVICE_KEY"
}
env_flowrun() {
  export FLOWRUN_DATABASE_URL="$(address flowrun "${FLOWRUN_DB_PASSWORD}")" FLOWRUN_GENERATE_SCHEMAS=true FLOWRUN_REDIS_URL="$REDIS" FLOWRUN_IDHUB_URL=http://idhub:38471 \
    FLOWRUN_DATA_URL="$(address flowrun "${FLOWRUN_DB_PASSWORD}")" FLOWRUN_CONTROL_URL=http://control:31748 FLOWRUN_MAIL_URL="$(url_of mail 33917)" FLOWRUN_ISSUER="$PUBLIC_URL" FLOWRUN_SERVICE_KEY="$FLOWRUN_SERVICE_KEY"
}
env_mail() {
  export MAIL_DATABASE_URL="$(address mail "${MAIL_DB_PASSWORD:-}")" MAIL_GENERATE_SCHEMAS=true MAIL_REDIS_URL="$REDIS" MAIL_SECRET="$INSTANCE_SECRET" MAIL_SERVICE_KEY="${MAIL_SERVICE_KEY:-}" \
    MAIL_IDHUB_URL=http://idhub:38471 MAIL_CONTROL_URL=http://control:31748 MAIL_FLOWRUN_URL="$(url_of flowrun 46093)"   # MAIL_SMTP_*, MAIL_SENDER and MAIL_SENDLY_* are the container's own
}
env_functions() {
  export FUNCTIONS_DATA=/data/functions FUNCTIONS_REDIS_URL="$REDIS" FUNCTIONS_IDHUB_URL=http://idhub:38471 FUNCTIONS_SERVICE_KEY="${FUNCTIONS_SERVICE_KEY:-}" FUNCTIONS_SECRET="$INSTANCE_SECRET" \
    FUNCTIONS_PROJECT_URL="$PUBLIC_URL" FUNCTIONS_PUBLISHABLE_KEY="${PUBLISHABLE_KEY:-}" FUNCTIONS_PROJECT_REF="${PROJECT_REF:-local}" FUNCTIONS_AT_ONCE="${FUNCTIONS_AT_ONCE:-4}"
}
env_control() {
  export CONTROL_DATABASE_URL="$(address control "${CONTROL_DB_PASSWORD}")" CONTROL_GENERATE_SCHEMAS=true CONTROL_REDIS_URL="$REDIS" \
    CONTROL_SERVICE_KEY="$CONTROL_SERVICE_KEY" CONTROL_DATA_URL="$(address control "${CONTROL_DB_PASSWORD}")" CONTROL_SECRET="$INSTANCE_SECRET" \
    CONTROL_PUBLIC_URL="$PUBLIC_URL" CONTROL_PROJECT_REF="${PROJECT_REF:-local}" CONTROL_EDGE_PUBLIC_KEYS="$EDGE_PUBLIC_KEYS" CONTROL_STUDIO_MODE="${EDGE_SEED:+self-hosted}" CONTROL_OFF="${PAWABASE_OFF:-}" CONTROL_MAIL_URL="$(url_of mail 33917)" CONTROL_FUNCTIONS_URL="$(url_of functions 37619)"
}
env_logs() {
  if on_sqlite; then   # one small file: a day of single requests and log lines, a week of totals by the minute, a month by the hour
    export LOGS_DAYS="${LOGS_DAYS:-1}" LOGS_MAX_MB="${LOGS_MAX_MB:-200}" LOGS_MINUTE_DAYS="${LOGS_MINUTE_DAYS:-7}" LOGS_HOUR_DAYS="${LOGS_HOUR_DAYS:-30}" LOGS_RETENTION_INTERVAL="${LOGS_RETENTION_INTERVAL:-300}"
  fi
  export LOGS_DATABASE_URL="$(address logs "${LOGS_DB_PASSWORD}")" LOGS_LEADER_URL="$(address logs "${LOGS_DB_PASSWORD}")" \
    LOGS_PROJECT="${PROJECT_REF:-local}" LOGS_TOKEN LOGS_PUBLIC_KEYS="$EDGE_PUBLIC_KEYS" LOGS_ACCESS_LOG=/front-logs/access.log LOGS_REQUESTS_DAYS="${LOGS_DAYS:-7}" LOGS_LOGS_DAYS="${LOGS_DAYS:-7}"
  ln -sfn /var/log/postgresql /pg-logs
}

case "$1" in
  db)
    exec runuser -u postgres -- /usr/lib/postgresql/17/bin/postgres -D /data/pg -p 24583 -c listen_addresses=127.0.0.1 \
      -c max_connections="$PG_MAX_CONNECTIONS" -c shared_buffers="$PG_SHARED_BUFFERS" -c effective_cache_size="$PG_CACHE_SIZE" -c work_mem="$PG_WORK_MEM" \
      -c maintenance_work_mem="$PG_MAINTENANCE_MEM" -c max_wal_size="$PG_MAX_WAL" -c max_parallel_workers_per_gather="$PG_PARALLEL" \
      -c dynamic_shared_memory_type=mmap -c max_worker_processes="$(nproc)" -c max_parallel_workers="$(nproc)" -c max_logical_replication_workers=0 -c autovacuum_max_workers=2 -c jit=off -c random_page_cost=1.1 -c checkpoint_timeout=15min -c wal_compression=on \
      -c logging_collector=on -c log_destination=jsonlog -c log_directory=/var/log/postgresql -c log_filename=postgres-%H.log -c log_file_mode=0644 \
      -c log_rotation_age=60 -c log_rotation_size=0 -c log_truncate_on_rotation=on -c log_min_duration_statement=500 -c log_parameter_max_length=0 ;;
  cache)
    # the password goes in a file only redis reads: on the command line, everything in the container could see it
    (umask 077; printf 'requirepass "%s"\n' "$REDIS_PASSWORD" > /tmp/redis.conf); chown redis:redis /tmp/redis.conf
    exec runuser -u redis -- redis-server /tmp/redis.conf --port 22917 --bind 127.0.0.1 --appendonly yes --dir /data/redis ;;
  idhub)
    common "$IDHUB_WORKERS"; env_idhub
    run_py idhub .venv/bin/uvicorn idhub.app:app $UV --port 38471 --limit-concurrency 250 --proxy-headers ;;
  tablo)
    common "$TABLO_WORKERS"; env_tablo
    wait_for 38471; run_py tablo .venv/bin/uvicorn tablo.app:app $UV --port 29653 --proxy-headers ;;
  storage_api)
    common "$STORAGE_API_WORKERS"; env_storage_api
    wait_for 38471; mkdir -p /data/files; ln -sfn /data/files /srv/apps/storage_api/files 2>/dev/null || true
    run_py storage_api .venv/bin/uvicorn storage_api.app:app $UV --port 35219 --proxy-headers ;;
  realtime)
    common "$REALTIME_WORKERS"; env_realtime
    wait_for 38471; run_py realtime .venv/bin/uvicorn realtime.app:app $UV --port 41827 --ws-ping-interval 30 --ws-ping-timeout 90 --ws-max-size 1048576 --proxy-headers ;;
  flowrun)
    common "$FLOWRUN_WORKERS"; env_flowrun
    wait_for 38471; run_py flowrun .venv/bin/uvicorn flowrun.app:app $UV --port 46093 --proxy-headers ;;
  mail)
    common "$MAIL_WORKERS"; env_mail
    run_py mail .venv/bin/uvicorn mail.app:app $UV --port 33917 --proxy-headers ;;
  functions)   # one process, whatever the size
    common 1; env_functions
    run_py functions .venv/bin/uvicorn functions.app:app --factory $UV --port 37619 --proxy-headers ;;
  control)
    common "$CONTROL_WORKERS"; env_control
    wait_for 38471; run_py control .venv/bin/uvicorn control.app:app $UV --port 31748 --proxy-headers ;;
  logs)
    on_sqlite || wait_for 24583; export WEB_CONCURRENCY="$LOGS_WORKERS"; env_logs
    run_py logs .venv/bin/uvicorn logs.app:app $UV --port 44219 ;;
  services)   # all of them in the same processes (PAWABASE_SHARED, see profile.sh)
    common "$PAWABASE_SHARED"; for part in idhub tablo storage_api realtime flowrun mail functions control logs; do "env_$part"; done
    [ "$PAWABASE_SHARED" = 1 ] || export PAWABASE_OFF="${PAWABASE_OFF:+$PAWABASE_OFF,}functions"   # it owns its database, so only one process can run it: then it has its own
    mkdir -p /data/files; ln -sfn /data/files /srv/apps/together/files
    run_py together .venv/bin/python -m together ;;
  gateway)
    for p in 38471 29653 35219 31748; do wait_for $p; done; is_off realtime || wait_for 41827
    PARTS=()   # flows make routes of their own; the logs service reads the request log and keeps it short
    is_off flowrun || { wait_for 46093; PARTS+=(--providers.http.endpoint=http://flowrun:46093/internal/v1/gateway-routes --providers.http.pollInterval=3s --providers.http.pollTimeout=3s); }
    is_off logs || PARTS+=(--accesslog=true --accesslog.format=json --accesslog.filepath=/front-logs/access.log \
      --accesslog.fields.defaultmode=keep --accesslog.fields.headers.defaultmode=drop --accesslog.fields.headers.names.User-Agent=keep \
      --accesslog.fields.headers.names.X-Forwarded-For=keep --accesslog.fields.headers.names.X-Pb-Role=keep --accesslog.fields.headers.names.X-Pb-Key=keep \
      --accesslog.fields.headers.names.X-Request-Id=keep)
    export ALLOWED_ORIGINS="${ALLOWED_ORIGINS:-},${PUBLIC_URL}" RATE_PER_MINUTE="${RATE_PER_MINUTE:-0}"
    exec /gateway/entrypoint.sh --providers.file.directory=/etc/traefik/dynamic --providers.file.watch=true \
      --experimental.localPlugins.pawabase_gateway.moduleName=github.com/pawabase/pawabase_gateway \
      --entrypoints.web.address=:80 --entrypoints.websecure.address=:443 \
      --entrypoints.web.http.middlewares=retry@file --entrypoints.websecure.http.middlewares=retry@file --entrypoints.websecure.http.tls=true \
      --entrypoints.web.forwardedHeaders.insecure=true --entrypoints.websecure.forwardedHeaders.insecure=true \
      --entrypoints.web.transport.respondingTimeouts.readTimeout=0s --entrypoints.websecure.transport.respondingTimeouts.readTimeout=0s \
      --entrypoints.ping.address=:8082 --ping.entryPoint=ping "${PARTS[@]}" --log.level=INFO ;;
  studio)
    wait_for 80
    export HOST=0.0.0.0 PORT=43519 NODE_ENV=production STUDIO_PROJECT="${PROJECT_REF:-local}" STUDIO_API_URL="${STUDIO_API_URL:-$PUBLIC_URL}" \
      STUDIO_ADMIN_TOKEN="$ADMIN_TOKEN" STUDIO_EDGE_SEED="$EDGE_SEED" STUDIO_EDGE_PUBLIC_KEYS="$EDGE_PUBLIC_KEYS"
    cd /srv/studio; exec /nodejs/bin/node server/index.mjs ;;
  *) echo "unknown part $1" >&2; exit 1 ;;
esac
