#!/usr/bin/env bash
# Starts a Pawabase instance on a Cloud project VM from the bundle unpacked in /opt/pawabase (the base image's bootstrap runs this at every boot).
# What runs is whatever versions.env says. The first time, versions.env is made from the <SERVICE>_VERSION values Cloud wrote into .env.
# Needs in .env: DOCKERHUB_ORG (default "pawabase"), optionally DOCKERHUB_USER and DOCKERHUB_TOKEN (a read-only token).
set -euo pipefail
cd /opt/pawabase
. docker/vm/lib.sh

# First boot: versions.env is made from the <SERVICE>_VERSION values Cloud wrote into .env. A later boot keeps what updates have set.
[ -s versions.env ] || grep -E '^[A-Z_]+_VERSION=' .env > versions.env || true
touch versions.env
grep -v '^[A-Z_]*_VERSION=' .env > .env.new || true
mv .env.new .env && chmod 600 .env
ORG="$(env_value DOCKERHUB_ORG)"; ORG="${ORG:-pawabase}"
grep -v '^PAWABASE_REGISTRY=' .env > .env.new || true; printf 'PAWABASE_REGISTRY=%s\n' "$ORG" >> .env.new; mv .env.new .env; chmod 600 .env

docker_login
bash docker/vm/recovery.sh mend || true   # a restore the restart cut short
if single; then
  [ -n "$(installed_version pawabase)" ] || set_version pawabase latest
  small_swap
  if grep -q '"state": "running"' move.json 2>/dev/null; then   # the server restarted in the middle of a move to Postgres: the project goes on as it was
    move_clear; echo '{"state": "failed", "step": "The server restarted", "report": null}' > move.json
  fi
  docker pull --quiet "$(single_image)"
  run_single 300
  recovery_resume   # a move or a backup that was cut short had paused it
  cp versions.env .versions.good
  exit 0
fi
$COMPOSE pull --quiet
database_up
$COMPOSE up -d --no-build --wait --wait-timeout 600
cp versions.env .versions.good
