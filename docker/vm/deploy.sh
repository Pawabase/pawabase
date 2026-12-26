#!/usr/bin/env bash
# Installs a newer "deploy" release (the compose files and these scripts) over a running instance: deploy.sh <version>.
# Only files from the bundle are replaced; .env and versions.env (the project's own values and the versions of its services) are never touched.
# Services whose definition did not change keep running; one whose definition did is recreated by compose, so a release that changes a service's
# definition should say so in its notes (the planner treats the bundle like any part: patch and minor only on the policies that allow them).
set -euo pipefail
cd /opt/pawabase
. docker/vm/lib.sh
VERSION="${1:?usage: deploy.sh <version>}"
REPO="$(env_value PAWABASE_REPO)"; REPO="${REPO:-Pawabase/pawabase}"
OLD="$(cat RELEASE 2>/dev/null || true)"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
curl -fsSL --retry 5 --retry-all-errors "https://github.com/$REPO/releases/download/deploy-v$VERSION/bundle.tgz" | tar -xz -C "$WORK"
[ -f "$WORK/compose.yml" ] && [ -d "$WORK/docker" ] || { echo "the bundle for deploy-v$VERSION is not a deploy bundle" >&2; exit 1; }

SAVE="$(mktemp -d)"; cp -a compose.yml docker "$SAVE/"; [ -f RELEASE ] && cp RELEASE "$SAVE/" || true
put() { rm -rf compose.yml docker; cp -a "$WORK/compose.yml" "$WORK/docker" .; [ -f "$WORK/RELEASE" ] && cp "$WORK/RELEASE" RELEASE || echo "$VERSION" > RELEASE; }
put
if single; then . docker/vm/lib.sh; run_single && { bash docker/vm/recovery.sh up || true; echo "deploy $OLD -> $VERSION"; exit 0; }; fi   # started again with the new scripts
if single || ! . docker/vm/lib.sh || ! $COMPOSE config --quiet || ! database_up || ! $COMPOSE up -d --no-build --remove-orphans --wait --wait-timeout 300; then
  echo "deploy-v$VERSION did not come up; putting $OLD back" >&2
  rm -rf compose.yml docker; cp -a "$SAVE/compose.yml" "$SAVE/docker" .; [ -f "$SAVE/RELEASE" ] && cp "$SAVE/RELEASE" RELEASE
  . docker/vm/lib.sh   # the old one again
  if single; then run_single || true; else $COMPOSE up -d --no-build --wait --wait-timeout 300 || true; fi
  exit 1
fi
bash docker/vm/recovery.sh up || true
cp versions.env .versions.good
echo "deploy $OLD -> $VERSION"
