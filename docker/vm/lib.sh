# Shared by start.sh and rollout.sh (sourced). The instance is /opt/pawabase; which version of each service runs is in versions.env, one line
# per service (TABLO_VERSION=1.4.2), so updating one service changes one line and nothing else.
cd /opt/pawabase
COMPOSE="docker compose --env-file .env --env-file versions.env -f compose.yml -f docker/compose/prod.yml -f docker/compose/public.yml"
env_value() { sed -n "s/^$1=//p" .env | head -1; }
# A server made before mail was a service of its own has no key for it, and only Cloud can sign one: it runs without Mail until .env has both.
has_mail() { [ -n "$(env_value MAIL_SERVICE_KEY)" ] && [ -n "$(env_value MAIL_DB_PASSWORD)" ]; }
has_functions() { [ -n "$(env_value FUNCTIONS_SERVICE_KEY)" ]; }   # the same for Functions
# The parts this project leaves out: what PAWABASE_OFF in .env names, and what has no key.
runs() { case ",$PAWABASE_OFF," in *",$1,"*) return 1 ;; esac; }
off_parts() {
  PAWABASE_OFF="$(env_value PAWABASE_OFF | tr ',' '\n' | grep -xE 'functions|mail' | paste -sd, - || true)"
  has_mail || ! runs mail || PAWABASE_OFF="${PAWABASE_OFF:+$PAWABASE_OFF,}mail"
  has_functions || ! runs functions || PAWABASE_OFF="${PAWABASE_OFF:+$PAWABASE_OFF,}functions"
  export PAWABASE_OFF
}
off_parts
for part in functions mail; do runs "$part" || COMPOSE="$COMPOSE -f docker/compose/without-$part.yml"; done
! runs mail || COMPOSE="$COMPOSE --profile mail"
version_var() { printf '%s_VERSION' "$(printf '%s' "$1" | tr '[:lower:]' '[:upper:]')"; }
installed_version() { sed -n "s/^$(version_var "$1")=//p" versions.env | head -1; }
set_version() {
  local var; var="$(version_var "$1")"
  if grep -q "^$var=" versions.env; then sed -i "s/^$var=.*/$var=$2/" versions.env; else echo "$var=$2" >> versions.env; fi
}
docker_login() {
  local user token; user="$(env_value DOCKERHUB_USER)"; token="$(env_value DOCKERHUB_TOKEN)"
  # A logged-in pull counts against our account, not against this server's shared address.
  if [ -n "$user" ] && [ -n "$token" ]; then printf '%s' "$token" | docker login --username "$user" --password-stdin >/dev/null; fi
}
database_roles() {   # what the roles may do, also on a database made by an older version
  $COMPOSE exec -T db psql -q -v ON_ERROR_STOP=1 -p 24583 -U postgres < docker/db/roles.sql || echo "could not set the database roles; Studio's SQL editor may not work" >&2
  MAIL_DB_PASSWORD="$(env_value MAIL_DB_PASSWORD)" sh docker/db/mail.sh | $COMPOSE exec -T db psql -q -v ON_ERROR_STOP=1 -p 24583 -U postgres -d pawabase || echo "could not make Mail's part of the database; Mail may not work" >&2
}
database_up() {   # the database first, with every role a service signs in as, then the rest can start
  $COMPOSE up -d --no-build --wait --wait-timeout 300 db && database_roles
}

# A project on SQLite (PAWABASE_DB=sqlite in .env) is one container, the all-in-one image, instead of one per service: it needs a fraction of the
# memory. Its version is PAWABASE_VERSION, and everything it keeps is in the pawabase-data volume.
single() { [ "$(env_value PAWABASE_DB)" = sqlite ]; }
single_image() { printf '%s/pawabase:%s' "$(env_value PAWABASE_REGISTRY)" "$(installed_version pawabase)"; }
run_single() {   # replaces the container; the project is away for the seconds it takes to start
  docker stop -t 30 pawabase >/dev/null 2>&1 || true; docker rm pawabase >/dev/null 2>&1 || true
  docker run -d --name pawabase --restart unless-stopped --init --security-opt no-new-privileges:true --log-opt max-size=10m --log-opt max-file=5 \
    -p 80:80 -p 443:443 -v pawabase-data:/data -v /opt/pawabase/.env:/data/.env:ro -e PAWABASE_DB=sqlite -e PAWABASE_OFF=studio "$(single_image)" >/dev/null
  for _ in $(seq 1 "${1:-180}"); do curl -fs -m 5 -o /dev/null http://127.0.0.1/status && return 0; sleep 1; done
  docker logs --tail 40 pawabase >&2; return 1
}
functions_copy() {   # what Functions keeps outside the database (code, values, schedules, webhooks): "save" to stdout, "load" from stdin
  if single; then docker exec -i pawabase sh -c "set -a; . /data/.env; set +a; cd /srv/apps/functions && .venv/bin/python -m functions.copy $1"
  else $COMPOSE exec -T functions .venv/bin/python -m functions.copy "$1"; fi
}
# Point in time recovery (docker/vm/recovery.sh): a container of its own, on the projects that have a recovery.env. It is released on its own (recovery-v*).
RECOVERY_VERSION=1.0.0
recovery_on() { [ -s recovery.env ]; }
recovery() { docker exec pawabase-recovery python3 -m recovery "$@"; }
recovery_up() {
  local image where; image="$(env_value PAWABASE_REGISTRY)/recovery:$RECOVERY_VERSION"
  docker image inspect "$image" >/dev/null 2>&1 || docker pull --quiet "$image" >/dev/null
  docker rm -fv pawabase-recovery >/dev/null 2>&1 || true
  if single; then where=(-e RECOVERY_ENGINE=sqlite -v pawabase-data:/data --memory 256m)
  else where=(-e RECOVERY_ENGINE=postgres --network pawabase-instance_default -v pawabase-instance_db:/var/lib/postgresql/data -v pawabase-instance_functions:/functions --memory 512m); fi
  # it signs in to the store with the token this project has for its files
  POSTGRES_PASSWORD="$(env_value POSTGRES_PASSWORD)" RECOVERY_TOKEN="$(env_value FILES_TOKEN)" docker run -d --name pawabase-recovery --restart unless-stopped --init --security-opt no-new-privileges:true \
    --log-opt max-size=10m --log-opt max-file=2 --cpu-shares 256 --env-file recovery.env -e POSTGRES_PASSWORD -e RECOVERY_TOKEN -v pawabase-recovery:/state "${where[@]}" "$image" >/dev/null
}
# Around anything that replaces the database's files. Trouble here never stops what the caller does: the history just begins again.
recovery_pause() { ! recovery_on || recovery "${1:-forget}" >/dev/null 2>&1 || true; }
recovery_resume() { ! recovery_on || { { [ "${1:-}" != again ] || recovery_up; } && recovery begin; } >/dev/null 2>&1 || true; }
detached() {   # $1: a name, $2: a command. In a unit of its own where there is systemd: what SSM starts can end with SSM's own command
  if [ "$(id -u)" = 0 ] && command -v systemd-run >/dev/null; then systemd-run --quiet --collect --unit "pawabase-$1-$(date +%s)" /bin/bash -c "exec bash /opt/pawabase/$2 > /opt/pawabase/$1.log 2>&1"
  else setsid bash $2 > "$1.log" 2>&1 < /dev/null & fi
}
move_clear() {   # what a move to Postgres that did not finish has left (docker/vm/move.sh). A project on SQLite has nothing else here
  single || return 0
  $COMPOSE down -v --remove-orphans --timeout 10 >/dev/null 2>&1 || true
}
small_swap() {   # a server with about 1 GB (or less than $1 MB): somewhere to put what is not in use, so a busy moment does not stop the project
  [ "$(awk '/^MemTotal/{print int($2/1024)}' /proc/meminfo)" -lt "${1:-1500}" ] && [ ! -e /swapfile ] || return 0
  fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile || { rm -f /swapfile; return 0; }
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
}
single || . docker/vm/sizes.sh
