#!/usr/bin/env bash
# Runs ON an API server, started over SSH by deploy/bin/deploy-cell.sh. With --repo it fetches the git TAG of the repository (a short-lived token, if the repo is
# private, comes in the bundle), builds the image from it here and moves the plane to it; without --repo it pulls a ready-made image for the tag
# blue/green: the new gateway starts next to the live one, takes traffic only once it is healthy, and the old one stops after that.
#
#   deploy-plane.sh --image ghcr.io/pawabase/pawabase --tag v1.4.0 [--dir /opt/pawabase] [--bundle PATH] [--project pawabase] [--workers 2]
#                   [--verify-timeout 240] [--drain 10] [--keep 3] [--dry-run] [--allow-secret-change] [--sync-env]
#
# The bundle it deploys is in --bundle (default <dir>/.deploy/incoming): docker-compose.yml and .env (rendered from the topology).
#
# THE SERVER'S .env IS NEVER REPLACED. Once a plane has a .env it belongs to the server: a release keeps every value in it, adds only the keys it does not have yet
# (so a new version can start), and logs, by name, where the topology would have set something different. Editing the file by hand is allowed and survives every
# release. `--sync-env` is the explicit opt-in to replace it with the rendered one (a backup is kept). The first deploy of a plane installs the rendered .env.
#
# Order: lock -> guards on .env -> pull -> PREFLIGHT (the new image checks this plane's own data plane) -> install -> start the idle slot ->
#        wait until it is healthy -> point the edge at it -> switch worker, scheduler and agent -> drain and stop the old slot -> clean up.
# Nothing user-facing stops while this happens. A failure before the edge moves leaves the old version serving untouched; a failure after it
# points the edge back at the old slot (still running until the very end) and restores the other services.
# The one exception is the first deploy onto a plane built before blue/green: the old single gateway stops a moment before the edge starts.
#
# MIGRATIONS: the new gateway migrates the database while the old one still serves, and the old workers run until they are switched. A migration
# must therefore keep working for the previous release (add before you remove). A release that cannot is marked [destructive-migration].
#
# Exit codes:  0 deployed   1 failed, previous version restored and healthy   2 failed and the restore failed too
#              3 failed and left for a person (a destructive migration may have run, or there was no previous version)
#              4 refused before anything changed (lock held, guard tripped, image missing, preflight failed)
set -Eeuo pipefail

DIR=/opt/pawabase BUNDLE="" PROJECT=pawabase IMAGE="" TAG="" REPO="" GIT_URL="" PRUNE_CACHE=0 WORKERS=2 VERIFY_TIMEOUT=240 DRAIN=10 KEEP=3 DRY_RUN=0 ALLOW_SECRET_CHANGE=0 SYNC_ENV=0
while [ $# -gt 0 ]; do
  case "$1" in
    --dir) DIR=$2; shift 2 ;;
    --bundle) BUNDLE=$2; shift 2 ;;
    --project) PROJECT=$2; shift 2 ;;
    --image) IMAGE=$2; shift 2 ;;
    --tag) TAG=$2; shift 2 ;;
    --repo) REPO=$2; shift 2 ;;       # build from this GitHub repository's tag (owner/name) instead of pulling an image
    --git-url) GIT_URL=$2; shift 2 ;; # where to fetch from instead of https://github.com/<repo>.git (tests)
    --workers) WORKERS=$2; shift 2 ;;
    --verify-timeout) VERIFY_TIMEOUT=$2; shift 2 ;;
    --drain) DRAIN=$2; shift 2 ;;
    --keep) KEEP=$2; shift 2 ;;
    --prune-cache) PRUNE_CACHE=1; shift ;;   # afterwards, drop Docker build cache older than a week
    --dry-run) DRY_RUN=1; shift ;;
    --allow-secret-change) ALLOW_SECRET_CHANGE=1; shift ;;
    --sync-env) SYNC_ENV=1; shift ;;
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

for f in docker-compose.yml .env; do
  [ -s "$INCOMING/$f" ] || die 4 "the bundle has no $f (looked in $INCOMING)"
done

# ── helpers ────────────────────────────────────────────────────────────────
compose() {
  docker compose -p "$PROJECT" -f "$DIR/docker-compose.yml" \
    --env-file "$DIR/.env" --env-file "$STATE/image.env" --env-file "$STATE/slots.env" "$@"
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
# The server's .env plus the keys it does not have yet (values from the rendered one). Existing lines are copied as they are, in order: nothing is changed or removed.
merge_env() { # existing rendered out
  local existing=$1 rendered=$2 out=$3 key added=0
  cp -p "$existing" "$out"
  [ -n "$(tail -c1 "$out")" ] && printf '\n' >> "$out"
  for key in $(cut -d= -f1 "$rendered" | grep -E '^[A-Z]' | sort -u); do
    if ! grep -q "^$key=" "$existing"; then
      if [ "$added" = 0 ]; then printf '# added by a release (%s): the keys this version needs that were not here yet\n' "$(date -u +%Y-%m-%d)" >> "$out"; added=1; fi
      grep -m1 "^$key=" "$rendered" >> "$out"
    fi
  done
}
sha() { sha256sum "$1" | cut -d' ' -f1; }

cid_of() { compose ps -q "$1" 2>/dev/null | head -n1; }
# A service is ready when its container runs and, where it has a healthcheck, is healthy. `compose up --wait` is not used: how it treats
# services that disable their healthcheck (the worker and scheduler) differs between Compose releases, and a deploy must not depend on that.
service_ready() {
  local id state health
  id=$(cid_of "$1"); [ -n "$id" ] || return 1
  state=$(docker inspect --format '{{.State.Status}}' "$id" 2>/dev/null || echo gone)
  health=$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$id" 2>/dev/null || true)
  [ "$state" = running ] && { [ -z "$health" ] || [ "$health" = healthy ]; }
}
wait_ready() { # timeout service...
  local timeout=$1 deadline svc bad; shift
  deadline=$(( $(date +%s) + timeout ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    bad=0; for svc in "$@"; do service_ready "$svc" || { bad=1; break; }; done
    [ "$bad" = 0 ] && return 0
    sleep 2
  done
  return 1
}

# ── blue/green plumbing ────────────────────────────────────────────────────
EDGE_DIR="$STATE/edge"
other_slot() { [ "$1" = blue ] && echo green || echo blue; }
slot_image_var() { [ "$1" = blue ] && echo PAWABASE_IMAGE_BLUE || echo PAWABASE_IMAGE_GREEN; }
write_slots_env() { # blue_image green_image
  printf 'PAWABASE_IMAGE_BLUE=%s\nPAWABASE_IMAGE_GREEN=%s\nPAWABASE_EDGE_DIR=%s\n' "$1" "$2" "$EDGE_DIR" > "$STATE/slots.env"
}
# The edge's whole configuration. Docker's resolver is asked per request, so the edge starts and survives even while a slot is down; switching
# the live slot is changing one line and reloading, which nginx does without dropping a connection. X-Pawabase-Slot says which slot answered.
write_edge_conf() { # slot
  mkdir -p "$EDGE_DIR"
  [ -f "$EDGE_DIR/default.conf" ] && cp -p "$EDGE_DIR/default.conf" "$EDGE_DIR/default.conf.prev" || true
  cat > "$EDGE_DIR/default.conf.tmp" <<'CONF'
map $http_upgrade $pawabase_connection { default upgrade; '' ''; }
map $http_x_forwarded_proto $pawabase_proto { default $http_x_forwarded_proto; '' $scheme; }
server {
  listen 8080;
  resolver 127.0.0.11 valid=5s ipv6=off;
  client_max_body_size 0;
  add_header X-Pawabase-Slot @SLOT@ always;
  location = /__edge { access_log off; return 200 "ok"; }
  location / {
    set $pawabase_upstream http://gateway-@SLOT@:8080;
    proxy_pass $pawabase_upstream;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $pawabase_proto;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $pawabase_connection;
    proxy_buffering off;
    proxy_request_buffering off;
    proxy_connect_timeout 5s;
    proxy_read_timeout 3600s;
    proxy_send_timeout 3600s;
  }
}
CONF
  sed -i "s/@SLOT@/$1/g" "$EDGE_DIR/default.conf.tmp"
  mv "$EDGE_DIR/default.conf.tmp" "$EDGE_DIR/default.conf"
}
edge_cid() { cid_of edge; }
# which slot answers through the edge right now (empty if none does)
edge_answers() { # path -> slot name
  local id; id=$(edge_cid); [ -n "$id" ] || return 1
  docker exec "$id" wget -S -q -O /dev/null "http://127.0.0.1:8080$1" 2>&1 | tr -d '\r' | awk 'tolower($1)=="x-pawabase-slot:" {print $2; exit}'
}
# Point the live edge at a slot: write the config, test it, reload, and see the slot answer. Puts the old config back if any step fails.
switch_edge() { # slot
  local id; id=$(edge_cid) || true
  [ -n "$id" ] || return 1
  write_edge_conf "$1"
  if ! docker exec "$id" nginx -t >/dev/null 2>&1; then
    [ -f "$EDGE_DIR/default.conf.prev" ] && cp -p "$EDGE_DIR/default.conf.prev" "$EDGE_DIR/default.conf"; return 1
  fi
  docker exec "$id" nginx -s reload >/dev/null 2>&1 || return 1
  local i; for i in $(seq 1 20); do
    [ "$(edge_answers /health)" = "$1" ] && return 0
    sleep 1
  done
  return 1
}
# The new gateway answers on its own address before it is allowed to take traffic.
slot_answers() { # slot
  local id; id=$(cid_of "gateway-$1"); [ -n "$id" ] || return 1
  docker exec "$id" python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3).status == 200 else 1)" >/dev/null 2>&1
}
stop_slot() { compose stop -t 30 "gateway-$1" >/dev/null 2>&1 || true; compose rm -sf "gateway-$1" >/dev/null 2>&1 || true; }
other_services() { compose up -d --no-build --scale "worker=$WORKERS" worker scheduler agent; }

PREVIOUS=""; [ -f "$STATE/current" ] && PREVIOUS=$(cat "$STATE/current")
ACTIVE=""; [ -f "$STATE/slot" ] && ACTIVE=$(cat "$STATE/slot")
case "$ACTIVE" in blue|green) TARGET=$(other_slot "$ACTIVE") ;; *) ACTIVE=""; TARGET=blue ;; esac
# a plane deployed before blue/green runs one gateway named `pawabase` that owns the gateway port
LEGACY=$(docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" --filter "label=com.docker.compose.service=pawabase" | head -n1)

# ── the configuration: the server's .env is kept ───────────────────────────────────────────────────────
ENV_SOURCE="$INCOMING/.env"   # a first deploy (or --sync-env) installs the rendered one
if [ -f "$DIR/.env" ] && [ "$SYNC_ENV" != 1 ]; then
  ENV_SOURCE="$STATE/env.merged"; mkdir -p "$STATE"
  merge_env "$DIR/.env" "$INCOMING/.env" "$ENV_SOURCE"
  log "keeping this server's .env (never replaced). Where this release would have set something different (key names only; + is added, ~ differs and was kept, - is only here):"
  env_keys_diff "$DIR/.env" "$INCOMING/.env" || true
elif [ -f "$DIR/.env" ]; then
  for key in $IMMUTABLE; do
    old=$(env_get "$DIR/.env" "$key"); new=$(env_get "$INCOMING/.env" "$key")
    if [ -n "$old" ] && [ "$old" != "$new" ] && [ "$ALLOW_SECRET_CHANGE" != 1 ]; then
      die 4 "$key differs from the one this plane already uses. Changing it would lock projects out of their data. Refusing (use --allow-secret-change only if you know why)."
    fi
  done
  log "--sync-env: replacing this server's .env with the rendered one (a backup is kept). Differences:"
  env_keys_diff "$DIR/.env" "$INCOMING/.env" || true
fi

# ── the image ──────────────────────────────────────────────────────────────
if [ -n "$REPO" ]; then
  # Pull the TAG, not an image: fetch exactly that tag of the repository and build here. A token (short-lived, read-only) is only needed for a private repository;
  # it arrives as a file in the bundle and is handed to git through GIT_ASKPASS, so it is never in a command line, a URL or .git/config, and it is deleted after the fetch.
  SRC="$STATE/src/$TAG"
  log "fetching tag $TAG of $REPO"
  rm -rf "$SRC"; mkdir -p "$SRC"; git init -q "$SRC"
  ASKPASS=$(mktemp "$STATE/askpass.XXXXXX"); chmod 700 "$ASKPASS"
  cat > "$ASKPASS" <<ASK
#!/bin/sh
case "\$1" in *sername*) echo x-access-token ;; *) cat "$INCOMING/git-token" 2>/dev/null ;; esac
ASK
  if ! GIT_TERMINAL_PROMPT=0 GIT_ASKPASS="$ASKPASS" git -C "$SRC" -c credential.helper= fetch -q --depth 1 "${GIT_URL:-https://github.com/$REPO.git}" "+refs/tags/$TAG:refs/tags/$TAG" 2>"$STATE/fetch.err"; then
    rm -f "$ASKPASS" "$INCOMING/git-token"
    die 4 "cannot fetch tag $TAG of $REPO: $(sed 's/[Tt]oken[^ ]*//g' "$STATE/fetch.err" | head -c 300). Does the tag exist, and is there a token for a private repository?"
  fi
  rm -f "$ASKPASS" "$INCOMING/git-token" "$STATE/fetch.err"
  git -C "$SRC" -c advice.detachedHead=false checkout -q "tags/$TAG"
  # (read into a variable first: `grep -q` ends a pipe early, which pipefail would count as "not found")
  NOTES="$(git -C "$SRC" tag -l --format='%(contents)' "$TAG"; git -C "$SRC" log -1 --format=%B)"
  if grep -qi '\[destructive-migration\]' <<<"$NOTES"; then DESTRUCTIVE=true; else DESTRUCTIVE=false; fi
  log "building $REF from the tag (this takes a few minutes)"
  # --network host: the build uses the server's own network path, so a bridge/MTU problem cannot stall its downloads
  if ! docker build --network host --progress=plain -t "$REF" --label "org.opencontainers.image.version=$TAG" --label "org.pawabase.destructive-migration=$DESTRUCTIVE" "$SRC" >"$STATE/build.log" 2>&1; then
    echo "---- the last lines of the build:"; tail -n 40 "$STATE/build.log" | sed 's/^/    | /'
    echo "---- free disk and memory:"; df -h / | tail -1; free -m | sed -n 2p
    die 4 "building $TAG failed (the log is $STATE/build.log). Nothing was changed."
  fi
  rm -f "$STATE/build.log"
else
  if [ -n "${REGISTRY_TOKEN:-}" ]; then
    printf '%s' "$REGISTRY_TOKEN" | docker login "${IMAGE%%/*}" -u "${REGISTRY_USER:-token}" --password-stdin >/dev/null 2>&1 || die 4 "registry login failed"
  fi
  log "pulling $REF"
  docker pull -q "$REF" >/dev/null || die 4 "cannot pull $REF (is the tag built and the registry reachable?)"
  DESTRUCTIVE=$(docker image inspect --format '{{ index .Config.Labels "org.pawabase.destructive-migration" }}' "$REF" 2>/dev/null || true)
fi

# ── preflight: the NEW image, this plane's real configuration, nothing touched yet ──
log "preflight: can $TAG reach this plane's data plane?"
if ! timeout 120 docker run --rm --env-file "$ENV_SOURCE" "$REF" agent check; then
  if [ "$DRY_RUN" = 1 ]; then
    log "preflight would fail right now (is the data plane up yet?). A dry run goes on; a real deploy would stop here and change nothing."
  else
    die 4 "preflight failed: the new image cannot reach the data plane with this configuration. Nothing was changed."
  fi
fi
if [ "$DRY_RUN" = 1 ]; then
  log "dry run: would start $REF in the $TARGET slot next to ${ACTIVE:-nothing} (live: ${PREVIOUS:-nothing}), then switch, with $WORKERS worker(s). Nothing was changed."
  exit 0
fi

# ── install ────────────────────────────────────────────────────────────────
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP="$STATE/backup/$STAMP"
mkdir -p "$BACKUP" "$EDGE_DIR"
for f in docker-compose.yml .env; do [ -f "$DIR/$f" ] && cp -p "$DIR/$f" "$BACKUP/$f"; done
for f in image.env slots.env; do [ -f "$STATE/$f" ] && cp -p "$STATE/$f" "$BACKUP/$f"; done
install -m 600 "$INCOMING/docker-compose.yml" "$DIR/docker-compose.yml"
install -m 600 "$ENV_SOURCE" "$DIR/.env"   # the server's own .env plus any keys it lacked (see above), or the rendered one on a first deploy / --sync-env
rm -f "$STATE/env.merged"
rm -f "$DIR/docker-compose.override.yml"
cp -p "$DIR/.env" "$STATE/env.applied"; sha "$DIR/.env" > "$STATE/env.sha256"
# the live slot keeps the image it runs; only the idle one is pointed at the new tag
LIVE_IMAGE=""
[ -n "$ACTIVE" ] && LIVE_IMAGE=$(env_get "$BACKUP/slots.env" "$(slot_image_var "$ACTIVE")")
[ -n "$LIVE_IMAGE" ] || LIVE_IMAGE="$IMAGE:${PREVIOUS:-$TAG}"
if [ "$TARGET" = blue ]; then write_slots_env "$REF" "$LIVE_IMAGE"; else write_slots_env "$LIVE_IMAGE" "$REF"; fi
[ -f "$STATE/image.env" ] || printf 'PAWABASE_IMAGE=%s\n' "$REF" > "$STATE/image.env"   # compose needs the file to exist; the real value is set after the switch

ACTIVE_UP=0; [ -n "$ACTIVE" ] && service_ready "gateway-$ACTIVE" && ACTIVE_UP=1 || true
SWITCHED=0

# Put things back as they were. The old slot is still running at this point, so this is instant when there is a live version to return to.
rollback() {
  if [ "$DESTRUCTIVE" = "true" ]; then
    log "$TAG is marked as having a destructive migration: not rolling back automatically. A person must decide."
    return 3
  fi
  if [ "$ACTIVE_UP" != 1 ] && [ -z "$LEGACY" ]; then log "there is no live previous version to go back to"; return 3; fi
  if [ "$SWITCHED" = 1 ] && [ -z "$LEGACY" ]; then
    log "pointing the edge back at the $ACTIVE slot"
    switch_edge "$ACTIVE" || { log "could not switch the edge back"; return 2; }
  fi
  [ -n "$LEGACY" ] && [ "$SWITCHED" = 1 ] && { log "the old single gateway was already replaced; this one needs a person"; return 3; }
  stop_slot "$TARGET"
  [ -f "$BACKUP/docker-compose.yml" ] && install -m 600 "$BACKUP/docker-compose.yml" "$DIR/docker-compose.yml"
  [ "$SYNC_ENV" = 1 ] && [ -f "$BACKUP/.env" ] && install -m 600 "$BACKUP/.env" "$DIR/.env"   # only a --sync-env replaced it; otherwise the .env is as the server had it plus added keys
  for f in image.env slots.env; do [ -f "$BACKUP/$f" ] && cp -p "$BACKUP/$f" "$STATE/$f"; done
  cp -p "$DIR/.env" "$STATE/env.applied"; sha "$DIR/.env" > "$STATE/env.sha256"
  if [ "$SWITCHED" = 1 ]; then
    other_services >/dev/null 2>&1 && wait_ready "$VERIFY_TIMEOUT" worker scheduler agent || { log "the previous worker, scheduler and agent did not come back healthy"; return 2; }
  fi
  if [ -n "$LEGACY" ] && [ "$SWITCHED" = 0 ] && [ "$(docker inspect --format '{{.State.Running}}' "$LEGACY" 2>/dev/null)" = true ]; then
    log "restored: the single gateway of the older layout is still serving"; return 0
  fi
  if [ "$ACTIVE_UP" = 1 ] && service_ready "gateway-$ACTIVE"; then
    log "restored: $PREVIOUS is still serving from the $ACTIVE slot"; return 0
  fi
  log "the previous version is not healthy"; return 2
}

fail() {
  local reason=$1 code
  log "FAILED: $reason"
  compose ps 2>/dev/null || true
  compose logs --tail 30 "gateway-$TARGET" 2>/dev/null || true
  set +e; rollback; code=$?; set -e
  case $code in 0) exit 1 ;; 2) exit 2 ;; *) exit 3 ;; esac
}

# ── start the idle slot, beside the live one ───────────────────────────────
log "starting $REF in the $TARGET slot (${ACTIVE:-no slot} stays live until it is healthy)"
compose up -d --no-build "gateway-$TARGET" || fail "the $TARGET gateway did not start"
wait_ready "$VERIFY_TIMEOUT" "gateway-$TARGET" || fail "the $TARGET gateway did not become healthy within ${VERIFY_TIMEOUT}s"
slot_answers "$TARGET" || fail "the $TARGET gateway is running but does not answer /health"

# ── the edge: start it on first use, then point it at the new slot ─────────
if [ -z "$(edge_cid)" ] || ! service_ready edge; then
  write_edge_conf "$TARGET"
  if [ -n "$LEGACY" ]; then
    log "this plane still runs the single gateway of an older layout: stopping it now to hand its port to the edge (a few seconds)"
    docker stop -t 30 "$LEGACY" >/dev/null && docker rm "$LEGACY" >/dev/null
    SWITCHED=1
  fi
  compose up -d --no-build edge || fail "the edge did not start"
  wait_ready 60 edge || fail "the edge did not become healthy"
  [ "$(edge_answers /health)" = "$TARGET" ] || fail "the edge does not reach the $TARGET gateway"
  SWITCHED=1
else
  log "switching traffic to the $TARGET slot"
  SWITCHED=1
  switch_edge "$TARGET" || fail "the edge could not switch to the $TARGET gateway"
fi

# ── worker, scheduler and agent follow ─────────────────────────────────────
log "switching worker, scheduler and agent to $TAG"
printf 'PAWABASE_IMAGE=%s\n' "$REF" > "$STATE/image.env"
other_services || fail "worker, scheduler or agent did not start on $TAG"
wait_ready "$VERIFY_TIMEOUT" worker scheduler agent || fail "worker, scheduler or agent did not become healthy within ${VERIFY_TIMEOUT}s"

# ── verify ─────────────────────────────────────────────────────────────────
log "verifying: the agent can reach the data plane from the running plane"
compose exec -T agent python -m pawabase_server agent check >/dev/null || fail "the running agent cannot reach the data plane"

# ── done: let the old slot finish what it is serving, then stop it ─────────
printf '%s\n' "$TARGET" > "$STATE/slot"
if [ -n "$ACTIVE" ]; then
  log "draining the $ACTIVE slot (${DRAIN}s) and stopping it"
  sleep "$DRAIN"
  stop_slot "$ACTIVE"
fi
printf '%s\n' "$PROJECT" > "$STATE/project"
[ ! -f "$INCOMING/Makefile" ] || install -m 644 "$INCOMING/Makefile" "$DIR/Makefile"   # the plane's controls: `make help` in this directory
printf '%s\n' "$TAG" > "$STATE/current"
printf '%s %s (was %s)\n' "$STAMP" "$TAG" "${PREVIOUS:-none}" >> "$STATE/history"
# keep the images of the last $KEEP deployed tags, drop the rest of this repository's local images
mapfile -t KEEP_TAGS < <(tail -n "$KEEP" "$STATE/history" | awk '{print $2}' | sort -u)
# only images this tool built (they carry its label) are ever removed: an unrelated image that happens to share the name is left alone
for old in $(docker images --filter "label=org.pawabase.destructive-migration" --format '{{.Repository}}:{{.Tag}}' "$IMAGE" | grep -v '<none>' || true); do
  keep=0; for t in "${KEEP_TAGS[@]}"; do [ "$old" = "$IMAGE:$t" ] && keep=1; done
  [ "$keep" = 1 ] || docker rmi "$old" >/dev/null 2>&1 || true
done
for old in $(ls "$STATE/src" 2>/dev/null || true); do
  keep=0; for t in "${KEEP_TAGS[@]}"; do [ "$old" = "$t" ] && keep=1; done
  [ "$keep" = 1 ] || rm -rf "$STATE/src/$old"
done
[ "$PRUNE_CACHE" = 0 ] || docker builder prune -f --filter until=168h >/dev/null 2>&1 || true   # build cache older than a week (only when this deploy built something)
log "deployed $TAG (previous: ${PREVIOUS:-none})"
