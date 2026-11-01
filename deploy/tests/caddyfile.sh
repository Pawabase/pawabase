#!/usr/bin/env bash
# Tests the Caddyfile the HTTPS step writes (deploy/bin/caddyfile.py). No Docker, no network.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd); PY="python3 $HERE/../bin/caddyfile.py"
PASS=0 FAIL=0
ok() { PASS=$((PASS+1)); printf '  ok   %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL %s\n' "$1"; }
has() { if grep -q -- "$3" <<<"$2"; then ok "$1"; else bad "$1 (no '$3' in: $2)"; fi; }
lacks() { if grep -q -- "$3" <<<"$2"; then bad "$1 ('$3' present)"; else ok "$1"; fi; }

ip=$($PY https://203.0.113.10 https://203.0.113.10:8443 8080 8090)
has "an IP is served with Caddy's own certificate" "$ip" "tls internal"
has "and names that certificate for clients that send no host name (NAT)" "$ip" "default_sni 203.0.113.10"
has "the API is on 443" "$ip" "https://203.0.113.10 {"
has "the agent is on 8443" "$ip" "https://203.0.113.10:8443 {"
has "the gateway upstream" "$ip" "reverse_proxy 127.0.0.1:8080"
has "the agent upstream" "$ip" "reverse_proxy 127.0.0.1:8090"
same=$($PY https://203.0.113.10 https://203.0.113.10 8080 8090)
has "the agent moves to 8443 when it shares the IP" "$same" "https://203.0.113.10:8443 {"
name=$($PY https://api.example.com https://agent.example.com 8080 8090)
lacks "a domain gets real certificates (no internal CA)" "$name" "tls internal"
lacks "and needs no default_sni" "$name" "default_sni"
has "its API site" "$name" "^api.example.com {"
dup=$($PY https://x.example.com https://x.example.com 8080 8090)
has "a domain shared by both URLs puts the agent on 8443" "$dup" "^x.example.com:8443 {"
$PY https://x.example.com:9000 https://x.example.com:9000 8080 8090 >/dev/null 2>&1 && bad "two identical sites accepted" || ok "two identical sites are refused"
echo; echo "passed $PASS, failed $FAIL"
[ "$FAIL" = 0 ]
