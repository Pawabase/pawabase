#!/usr/bin/env bash
# Put HTTPS in front of the API plane: Caddy gets the certificates itself for the hostnames in the topology (api.url and api.agent_url) and forwards to the
# gateway (127.0.0.1:8080) and the agent (127.0.0.1:8090). DNS for both names must already point at the API server, and ports 80 and 443 must be open.
#   deploy/bin/https.sh <cell>
set -Eeuo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
TOPOLOGY=${TOPOLOGY:-$HERE/../topology.yml}
CELL=${1:?usage: https.sh <cell>}
topo() { python3 "$HERE/../lib/topology.py" --file "$TOPOLOGY" "$@"; }
host_of() { python3 -c 'import sys; from urllib.parse import urlsplit; print(urlsplit(sys.argv[1]).hostname or "")' "$1"; }
API_URL=$(topo get "$CELL" api.url); AGENT_URL=$(topo get "$CELL" api.agent_url)
TARGET="$(topo get "$CELL" api.user)@$(topo get "$CELL" api.host)"; PORT=$(topo get "$CELL" api.port)
GATEWAY=$(topo get "$CELL" api.gateway_port); AGENT=$(topo get "$CELL" api.agent_port)
CADDYFILE=$(python3 "$HERE/caddyfile.py" "$API_URL" "$AGENT_URL" "$GATEWAY" "$AGENT")
SSH=(ssh -p "$PORT" -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20)
SCP=(scp -P "$PORT" -o BatchMode=yes -o StrictHostKeyChecking=accept-new -q)
echo "==> HTTPS on $TARGET"
printf '%s\n' "$CADDYFILE" | sed 's/^/    /'
# the ports the Caddyfile listens on, for the server's own firewall
PORTS=$(printf '%s\n' "$CADDYFILE" | python3 -c 'import re,sys; print(" ".join(sorted({m or "443" for m in re.findall(r"^(?:https://)?[^ {:]+(?::(\d+))? \{", sys.stdin.read(), re.M)} | {"80"})))')
TMP=$(mktemp); trap 'rm -f "$TMP"' EXIT; printf '%s\n' "$CADDYFILE" > "$TMP"
"${SCP[@]}" "$TMP" "$TARGET:/tmp/pawabase-Caddyfile"
"${SSH[@]}" "$TARGET" bash -s -- $PORTS <<'REMOTE'
set -Eeuo pipefail
if ! command -v caddy >/dev/null 2>&1; then
  sudo -n apt-get update -qq && sudo -n apt-get install -y -qq debian-keyring debian-archive-keyring apt-transport-https gnupg curl >/dev/null
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo -n gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo -n tee /etc/apt/sources.list.d/caddy-stable.list >/dev/null
  sudo -n apt-get update -qq && sudo -n apt-get install -y -qq caddy >/dev/null
fi
sudo -n install -m 644 /tmp/pawabase-Caddyfile /etc/caddy/Caddyfile && rm -f /tmp/pawabase-Caddyfile
sudo -n caddy validate --config /etc/caddy/Caddyfile >/dev/null
sudo -n systemctl enable --now caddy >/dev/null 2>&1
sudo -n systemctl reload caddy
if command -v ufw >/dev/null 2>&1 && sudo -n ufw status | grep -q "Status: active"; then for p in "$@"; do sudo -n ufw allow "$p"/tcp >/dev/null; done; fi
REMOTE
case "$API_URL" in
  https://[0-9]*) echo "    done. This address has no domain yet, so it uses Caddy's own certificate: try  curl -k $API_URL/health/ready"
                  echo "    When your domain points at this server, set api.url and api.agent_url in the topology and run  make api-https  again." ;;
  *) echo "    done. Certificates are requested on the first visit; try: curl $API_URL/health/ready" ;;
esac
