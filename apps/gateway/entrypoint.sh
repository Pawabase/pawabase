#!/bin/sh
# The gateway's start: fills the project's settings into the route table, makes the access log one the logs service may read and empty, and
# runs Traefik. Everything it needs is in this image; the project's .env supplies the values.
set -eu
mkdir -p /etc/traefik/dynamic /front-logs
touch /front-logs/access.log
chmod 666 /front-logs/access.log
chmod 777 /front-logs
list() { printf '%s' "$1" | sed 's/[^,]*/"&"/g'; }
sed -e "s|__PUBLIC_KEYS__|$(list "${EDGE_PUBLIC_KEYS:?EDGE_PUBLIC_KEYS is not set}")|" \
    -e "s|__ORIGINS__|$(list "${ALLOWED_ORIGINS:-}")|" \
    -e "s|__DENIED__|$(list "${DENIED_KEYS:-}")|" \
    -e "s|__RATE__|${RATE_PER_MINUTE:-0}|" /gateway/routes.yml.tmpl > /etc/traefik/dynamic/routes.yml
# HTTPS: a certificate the owner mounts (Cloudflare's origin certificate, or their own) when there is one; otherwise Traefik makes a self-signed one,
# which a CDN set to "Full" accepts.
if [ -s /certs/origin.pem ] && [ -s /certs/origin.key ]; then
  printf 'tls:\n  certificates:\n    - certFile: /certs/origin.pem\n      keyFile: /certs/origin.key\n' > /etc/traefik/dynamic/tls.yml
fi
# A project without Flowrun has no flow routes to ask it for
case ",${PAWABASE_OFF:-}," in *,flowrun,*)
  for arg in "$@"; do shift; case "$arg" in --providers.http.*) ;; *) set -- "$@" "$arg" ;; esac; done ;;
esac
exec traefik "$@"
