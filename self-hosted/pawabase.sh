#!/usr/bin/env bash
# Everything for running Pawabase yourself. ./pawabase.sh help
set -euo pipefail
CALLED_FROM=$PWD
cd "$(dirname "$0")"

DEFAULT_VERSION=2.1.1

die() { echo "$*" >&2; exit 1; }
compose() { docker compose "$@"; }
value() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -1 || true; }
need_env() { [ -f .env ] || die "Not set up yet: ./pawabase.sh setup"; }

put() {  # put NAME VALUE: change one line of .env, keeping the rest
  local rest
  rest=$(grep -v "^$1=" .env || true)
  (umask 077; printf '%s\n%s=%s\n' "$rest" "$1" "$2" > .env)
}

help() {
  cat <<'TEXT'
./pawabase.sh setup [domain]        write .env (with a domain: HTTPS for it)
./pawabase.sh up                    start, and wait until it answers
./pawabase.sh down                  stop (your data stays)
./pawabase.sh status                what is running
./pawabase.sh logs [service]        follow the logs
./pawabase.sh backup                take a backup now
./pawabase.sh backups               list backups
./pawabase.sh restore NAME          put a backup back (replaces what is there)
./pawabase.sh upgrade VERSION       back up, then move to that version
./pawabase.sh deploy FILE [NAME]    deploy a function (NAME: the file's name)
TEXT
}

word() { (LC_ALL=C tr -dc 'A-Za-z0-9' < /dev/urandom || true) | head -c "$1"; }

setup() {
  [ ! -e .env ] || die ".env is there already; nothing changed"
  command -v docker >/dev/null && docker compose version >/dev/null 2>&1 || die "Install Docker with Compose first"
  local domain="${1:-}" port="${PORT:-8000}" url profiles="" proxies=0
  url="${PUBLIC_URL:-http://localhost:$port}"
  if [ -n "$domain" ]; then url="https://$domain" profiles=https proxies=1; fi
  (umask 077; cat > .env <<ENV
# Keep a copy of this file somewhere safe, apart from your backups.
PAWABASE_VERSION=${PAWABASE_VERSION:-$DEFAULT_VERSION}
NAME=${NAME:-pawabase}
BIND=127.0.0.1
PORT=$port
PUBLIC_URL=$url
DOMAIN=$domain
COMPOSE_PROFILES=$profiles
TRUSTED_PROXIES=$proxies

POSTGRES_PASSWORD=$(word 40)
# Everything sealed in the database is sealed with this. Losing it loses them.
PAWABASE_SECRET=$(word 64)
PUBLISHABLE_KEY=pb_pk_$(word 40)
SECRET_KEY=pb_sk_$(word 40)
ADMIN_EMAIL=${ADMIN_EMAIL:-admin@example.com}
ADMIN_PASSWORD=$(word 20)

BACKUP_EVERY_HOURS=24
BACKUP_KEEP_DAYS=7
BACKUP_OWNER=$(id -u):$(id -g)

# Email, for sign-in links and codes
SMTP_URL=
MAIL_FROM=
# Files in a bucket instead of on this server (then the backups do not hold them)
S3_BUCKET=
S3_REGION=
S3_ENDPOINT=
S3_ACCESS_KEY=
S3_SECRET_KEY=
ENV
  )
  mkdir -p backups
  echo "Wrote .env. Next: ./pawabase.sh up"
}

up() {
  need_env
  mkdir -p backups
  compose up -d --wait --wait-timeout 300 --remove-orphans || die "It did not start. See: ./pawabase.sh logs"
  echo "Pawabase is running: $(value PUBLIC_URL)"
  echo "Sign in to Studio with ADMIN_EMAIL and ADMIN_PASSWORD from self-hosted/.env"
}

backup() { need_env; mkdir -p backups; compose run --rm -T backups now; }

backups() { ls -1 backups 2>/dev/null | grep '^2' || echo "No backups yet"; }

restore() {
  need_env
  local name="${1:-}" from
  [ -n "$name" ] || die "Which one? ./pawabase.sh backups"
  from="backups/$name"
  [ -f "$from/checksums" ] || die "No complete backup called $name"
  local now
  now=$(printf '%s' "$(value PAWABASE_SECRET)" | { sha256sum 2>/dev/null || shasum -a 256; } | cut -c1-16)
  grep -q "^secret=$now$" "$from/about" ||
    die "That backup was made with another PAWABASE_SECRET. Put the old one in .env first."
  if [ "${2:-}" != "--yes" ]; then
    read -r -p "This replaces all current data with $name. Type yes to go on: " answer
    [ "$answer" = yes ] || die "Nothing changed"
  fi
  compose stop pawabase backups
  compose up -d --wait postgres
  compose --profile tools run --rm -T restore "$name" || die "Restore failed. Pawabase is left stopped."
  up
}

upgrade() {
  need_env
  local to="${1:-}" from
  [ -n "$to" ] || die "Which version? ./pawabase.sh upgrade 2.2.0"
  from=$(value PAWABASE_VERSION)
  docker pull "pawabase/pawabase:$to" || die "There is no image for $to; nothing changed"
  compose up -d --wait postgres
  backup || die "The backup failed; nothing changed"
  put PAWABASE_VERSION "$to"
  up || die "Version $to did not start. To go back: set PAWABASE_VERSION=$from in .env, then restore the backup just taken."
}

deploy() {
  local file="${1:-}" name url key at status how body answer
  case "$file" in /*|"") ;; *) file="$CALLED_FROM/$file" ;; esac
  [ -f "$file" ] || die "Which file? ./pawabase.sh deploy hello.ts"
  name="${2:-$(basename "$file")}"
  name="${name%.*}"
  url="${PAWABASE_URL:-http://127.0.0.1:$(value PORT)}"
  key="${PAWABASE_SECRET_KEY:-$(value SECRET_KEY)}"
  [ -n "$key" ] || die "Set PAWABASE_SECRET_KEY"
  command -v curl >/dev/null || die "curl is needed"
  at="$url/functions/v1/manage/functions"
  # The key is read by curl from a pipe, so it is not shown in the list of processes.
  ask() { printf 'header = "apikey: %s"\n' "$key" | curl -sS -K - "$@"; }
  status=$(ask -o /dev/null -w '%{http_code}' "$at/$name" 2>/dev/null || true)
  case "$status" in
    200) how=PATCH at="$at/$name" ;;
    404) how=POST ;;
    *) die "Could not reach $url (status $status). Check the address and the secret key." ;;
  esac
  scratch=$(mktemp -d)
  trap 'rm -rf "$scratch"' EXIT
  body="$scratch/body" answer="$scratch/answer"
  if command -v jq >/dev/null; then
    jq -n --rawfile source "$file" --arg name "$name" --arg how "$how" \
      '{source: $source} + (if $how == "POST" then {name: $name} else {} end)' > "$body"
  elif command -v python3 >/dev/null; then
    python3 -I -c 'import json,sys
b={"source":open(sys.argv[1],encoding="utf-8").read()}
if sys.argv[3]=="POST": b["name"]=sys.argv[2]
print(json.dumps(b))' "$file" "$name" "$how" > "$body"
  else
    die "jq or python3 is needed"
  fi
  status=$(ask -o "$answer" -w '%{http_code}' -X "$how" -H 'content-type: application/json' --data-binary "@$body" "$at")
  case "$status" in
    2*) echo "Deployed $name: $url/functions/v1/$name" ;;
    *) cat "$answer" >&2; echo >&2; die "Not deployed (status $status)" ;;
  esac
}

command="${1:-help}"
shift || true
case "$command" in
  setup|up|backup|backups|restore|upgrade|deploy|help) "$command" "$@" ;;
  down) need_env; compose --profile tools --profile https down ;;
  status) need_env; compose ps ;;
  logs) need_env; compose logs -f --tail 200 "$@" ;;
  *) help; exit 2 ;;
esac
