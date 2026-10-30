#!/usr/bin/env bash
# Runs ON an API server, started over SSH by deploy/bin/deploy-cell.sh. It never builds: it pulls the image for a tag and swaps the plane to it.
#
#   deploy-plane.sh --image ghcr.io/pawabase/pawabase --tag v1.4.0 [--dir /opt/pawabase] [--bundle PATH] [--project pawabase] [--workers 2]
#                   [--verify-timeout 240] [--keep 3] [--dry-run] [--allow-secret-change]
#
# The bundle it deploys is in --bundle (default <dir>/.deploy/incoming): docker-compose.yml, docker-compose.override.yml and .env (rendered from the topology).
#
# Order: lock -> guards on .env -> pull -> PREFLIGHT (the new image checks this plane's own data plane) -> install -> start -> verify -> clean up.
# A failure after install puts the previous version back.
#
# Exit codes:  0 deployed   1 failed, previous version restored and healthy   2 failed and the restore failed too
#              3 failed and left for a person (a destructive migration may have run, or there was no previous version)
#              4 refused before anything changed (lock held, guard tripped, image missing, preflight failed)
set -Eeuo pipefail

DIR=/opt/pawabase BUNDLE="" PROJECT=pawabase IMAGE="" TAG="" WORKERS=2 VERIFY_TIMEOUT=240 KEEP=3 DRY_RUN=0 ALLOW_SECRET_CHANGE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR=$2; shift 2 ;;
    --bundle) BUNDLE=$2; shift 2 ;;
    --project) PROJECT=$2; shift 2 ;;
    --image) IMAGE=$2; shift 2 ;;
    --tag) TAG=$2; shift 2 ;;
    --workers) WORKERS=$2; shift 2 ;;
    --verify-timeout) VERIFY_TIMEOUT=$2; shift 2 ;;
    --keep) KEEP=$2; shift 2 ;;
    --dry-run) DRY_RUN=1; shift ;;
    --allow-secret-change) ALLOW_SECRET_CHANGE=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 4 ;;
  esac
done
[ -n "$IMAGE" ] && [ -n "$TAG" ] || { echo "--image and --tag are required" >&2; exit 4; }

STATE="$DIR/.deploy"
INCOMING=${BUNDLE:-$STATE/incoming}   # each run uploads to a directory of its own, so a second run cannot disturb a running one
REF="$IMAGE:$TAG"
# Keys a deploy must never change on a plane that already exists: they derive or encrypt what projects already hold.
IMMUTABLE="PAWABASE_AGENT_SECRET_SEED PAWABASE_MASTER_KEY PAWABASE_JWT_MASTER_SECRET PAWABASE_INTERNAL_SECRET"

log() { printf '[%s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { local code=$1; shift; log "ERROR: $*"; exit "$code"; }

mkdir -p "$STATE/backup"
exec 9>"$STATE/lock"
flock -n 9 || die 4 "another deploy is already running on this server"

for f in docker-compose.yml docker-compose.override.yml .env; do
  [ -s "$INCOMING/$f" ] || die 4 "the bundle has no $f (looked in $INCOMING)"
done

# ── helpers ────────────────────────────────────────────────────────────────
compose() {
  docker compose -p "$PROJECT" -f "$DIR/docker-compose.yml" -f "$DIR/docker-compose.override.yml" \
    --env-file "$DIR/.env" --env-file "$STATE/image.env" "$@"
}
env_get() { grep -m1 "^$2=" "$1" 2>/dev/null | cut -d= -f2- || true; }
env_keys_diff() { # key names only: values never reach the log
  local old=$1 new=$2 key
  for key in $(cut -d= -f1 "$new" | grep -E '^[A-Z]' | sort -u); do
    if ! grep -q "^$key=" "$old"; then echo "  + $key"
    elif [ "$(env_get "$old" "$key")" != "$(env_get "$new" "$key")" ]; then echo "  ~ $key"; fi
  done
  for key in $(cut -d= -f1 "$old" | grep -E '^[A-Z]' | sort -u); do
    grep -q "^$key=" "$new" || echo "  - $key"
  done
}
sha() { sha256sum "$1" | cut -d' ' -f1; }

# Ready = every container of the project is running, and healthy where it has a healthcheck. `compose up --wait` is not used: how it treats
# services that disable their healthcheck (the worker and scheduler) differs between Compose releases, and a deploy must not depend on that.
wait_ready() {
  local timeout=$1 deadline ids id state health bad
  deadline=$(( $(date +%s) + timeout ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    ids=$(compose ps -q 2>/dev/null) || ids=""
    bad=0
    if [ -z "$ids" ]; then bad=1; fi
    for id in $ids; do
      state=$(docker inspect --format '{{.State.Status}}' "$id" 2>/dev/null || echo gone)
      health=$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$id" 2>/dev/null || true)
      if [ "$state" != running ] || { [ -n "$health" ] && [ "$health" != healthy ]; }; then bad=1; break; fi
    done
    [ "$bad" = 0 ] && return 0
    sleep 2
  done
  return 1
}
bring_up() { # start everything, then wait until it is ready
  compose up -d --no-build --remove-orphans --scale "worker=$WORKERS" || return 1
  wait_ready "$VERIFY_TIMEOUT"
}

PREVIOUS=""; [ -f "$STATE/current" ] && PREVIOUS=$(cat "$STATE/current")

# ── guards on the configuration ────────────────────────────────────────────
if [ -f "$DIR/.env" ]; then
  for key in $IMMUTABLE; do
    old=$(env_get "$DIR/.env" "$key"); new=$(env_get "$INCOMING/.env" "$key")
    if [ -n "$old" ] && [ "$old" != "$new" ] && [ "$ALLOW_SECRET_CHANGE" != 1 ]; then
      die 4 "$key differs from the one this plane already uses. Changing it would lock projects out of their data. Refusing (use --allow-secret-change only if you know why)."
    fi
  done
  if [ -f "$STATE/env.sha256" ]; then
    if [ "$(sha "$DIR/.env")" != "$(cat "$STATE/env.sha256")" ]; then
      echo "the .env on this server was edited by hand since the last deploy:"; env_keys_diff "$STATE/env.applied" "$DIR/.env" || true
      die 4 "refusing to overwrite a hand-edited .env. Put the change in deploy/topology.yml (or the cell's secrets), or restore $STATE/env.applied."
    fi
  else
    log "adopting the existing .env (first deploy by this workflow); a copy is kept in $STATE/backup. Differences from the rendered one:"
    env_keys_diff "$DIR/.env" "$INCOMING/.env" || true
  fi
fi

# ── the image ──────────────────────────────────────────────────────────────
if [ -n "${REGISTRY_TOKEN:-}" ]; then
  printf '%s' "$REGISTRY_TOKEN" | docker login "${IMAGE%%/*}" -u "${REGISTRY_USER:-token}" --password-stdin >/dev/null 2>&1 || die 4 "registry login failed"
fi
log "pulling $REF"
docker pull -q "$REF" >/dev/null || die 4 "cannot pull $REF (is the tag built and the registry reachable?)"
DESTRUCTIVE=$(docker image inspect --format '{{ index .Config.Labels "org.pawabase.destructive-migration" }}' "$REF" 2>/dev/null || true)

# ── preflight: the NEW image, this plane's real configuration, nothing touched yet ──
log "preflight: can $TAG reach this plane's data plane?"
if ! timeout 120 docker run --rm --env-file "$INCOMING/.env" "$REF" agent check; then
  die 4 "preflight failed: the new image cannot reach the data plane with this configuration. Nothing was changed."
fi
if [ "$DRY_RUN" = 1 ]; then
  log "dry run: would deploy $REF over ${PREVIOUS:-nothing} with $WORKERS worker(s). Nothing was changed."
  exit 0
fi

# ── install ────────────────────────────────────────────────────────────────
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP="$STATE/backup/$STAMP"
mkdir -p "$BACKUP"
for f in docker-compose.yml docker-compose.override.yml .env; do [ -f "$DIR/$f" ] && cp -p "$DIR/$f" "$BACKUP/$f"; done
[ -f "$STATE/image.env" ] && cp -p "$STATE/image.env" "$BACKUP/image.env"
for f in docker-compose.yml docker-compose.override.yml .env; do install -m 600 "$INCOMING/$f" "$DIR/$f"; done
cp -p "$DIR/.env" "$STATE/env.applied"; sha "$DIR/.env" > "$STATE/env.sha256"
printf 'PAWABASE_IMAGE=%s\n' "$REF" > "$STATE/image.env"

rollback() {
  [ -n "$PREVIOUS" ] || { log "there is no previous version to go back to"; return 3; }
  if [ "$DESTRUCTIVE" = "true" ]; then
    log "$TAG is marked as having a destructive migration: not rolling back automatically. A person must decide."
    return 3
  fi
  log "rolling back to $PREVIOUS"
  for f in docker-compose.yml docker-compose.override.yml .env; do [ -f "$BACKUP/$f" ] && install -m 600 "$BACKUP/$f" "$DIR/$f"; done
  cp -p "$DIR/.env" "$STATE/env.applied"; sha "$DIR/.env" > "$STATE/env.sha256"
  if [ -f "$BACKUP/image.env" ]; then cp -p "$BACKUP/image.env" "$STATE/image.env"; else printf 'PAWABASE_IMAGE=%s:%s\n' "$IMAGE" "$PREVIOUS" > "$STATE/image.env"; fi
  if bring_up >/dev/null 2>&1; then
    log "restored $PREVIOUS and it is healthy"; return 0
  fi
  log "the previous version did not come back healthy"; return 2
}

fail() {
  local reason=$1 code
  log "FAILED: $reason"
  compose ps 2>/dev/null || true
  compose logs --tail 30 pawabase 2>/dev/null || true
  set +e; rollback; code=$?; set -e
  case $code in 0) exit 1 ;; 2) exit 2 ;; *) exit 3 ;; esac
}

# ── start ──────────────────────────────────────────────────────────────────
log "starting $REF (gateway first, then workers, scheduler and agent)"
bring_up \
  || fail "the services did not become healthy within ${VERIFY_TIMEOUT}s"

# ── verify ─────────────────────────────────────────────────────────────────
log "verifying: the agent can reach the data plane from the running plane"
compose exec -T agent python -m pawabase_server agent check >/dev/null || fail "the running agent cannot reach the data plane"

# ── done ───────────────────────────────────────────────────────────────────
printf '%s\n' "$TAG" > "$STATE/current"
printf '%s %s (was %s)\n' "$STAMP" "$TAG" "${PREVIOUS:-none}" >> "$STATE/history"
# keep the images of the last $KEEP deployed tags, drop the rest of this repository's local images
mapfile -t KEEP_TAGS < <(tail -n "$KEEP" "$STATE/history" | awk '{print $2}' | sort -u)
for old in $(docker images --format '{{.Repository}}:{{.Tag}}' "$IMAGE" | grep -v '<none>' || true); do
  keep=0; for t in "${KEEP_TAGS[@]}"; do [ "$old" = "$IMAGE:$t" ] && keep=1; done
  [ "$keep" = 1 ] || docker rmi "$old" >/dev/null 2>&1 || true
done
log "deployed $TAG (previous: ${PREVIOUS:-none})"
