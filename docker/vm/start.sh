#!/usr/bin/env bash
# Starts (or updates) a Pawabase instance on a Cloud project VM, from the release bundle that is already unpacked in /opt/pawabase.
# Called by the small bootstrap script the base image holds. Lives here, in the repo, so it changes with the release and not with the image.
#
# Needs in /opt/pawabase/.env (Cloud writes them at launch): DOCKERHUB_USER and DOCKERHUB_TOKEN (a read-only token, optional),
# DOCKERHUB_ORG (where the images are, default "pawabase"). The release is the one named in RELEASE (inside the bundle).
set -euo pipefail
cd /opt/pawabase
env_value() { sed -n "s/^$1=//p" .env | head -1; }

RELEASE="$(cat RELEASE)"
ORG="$(env_value DOCKERHUB_ORG)"; ORG="${ORG:-pawabase}"
USER_NAME="$(env_value DOCKERHUB_USER)"; TOKEN="$(env_value DOCKERHUB_TOKEN)"
PREVIOUS="$(cat .current 2>/dev/null || true)"

# A logged-in pull counts against our account, not against this server's shared address.
if [ -n "$USER_NAME" ] && [ -n "$TOKEN" ]; then printf '%s' "$TOKEN" | docker login --username "$USER_NAME" --password-stdin >/dev/null; fi

# Which images this server runs belongs to the release, not to the project's own settings.
grep -v '^PAWABASE_\(REGISTRY\|TAG\)=' .env > .env.new || true
printf 'PAWABASE_REGISTRY=%s\nPAWABASE_TAG=%s\n' "$ORG" "$RELEASE" >> .env.new
chmod 600 .env.new && mv .env.new .env

COMPOSE="docker compose -f compose.yml -f docker/compose/prod.yml -f docker/compose/public.yml"
$COMPOSE pull --quiet
if $COMPOSE up -d --no-build --wait; then
  echo "$RELEASE" > .current
  exit 0
fi
# An update that does not come up goes back to what ran before.
if [ -n "$PREVIOUS" ] && [ "$PREVIOUS" != "$RELEASE" ]; then
  sed -i "s/^PAWABASE_TAG=.*/PAWABASE_TAG=$PREVIOUS/" .env
  $COMPOSE up -d --no-build --wait && echo "release $RELEASE did not start; went back to $PREVIOUS" >&2
fi
exit 1
