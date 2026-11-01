#!/usr/bin/env bash
# Tests the CI runner's `ssh` stand-in (deploy/ci/ssh-shim.sh) without any server: a fake "real ssh" records what it is asked to run. Fast, no Docker, no network.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT
PASS=0 FAIL=0
ok() { PASS=$((PASS+1)); printf '  ok   %s\n' "$1"; }
bad() { FAIL=$((FAIL+1)); printf '  FAIL %s\n' "$1"; }
eq() { if [ "$2" = "$3" ]; then ok "$1"; else bad "$1 (expected '$3', got '$2')"; fi; }

# the "real ssh": prints its arguments one per line
printf '#!/bin/sh\nfor a in "$@"; do printf "%%s\\n" "$a"; done\n' > "$WORK/real-ssh"; chmod +x "$WORK/real-ssh"
cat > "$WORK/env" <<ENV
REAL_SSH='$WORK/real-ssh'
KEY='$WORK/key'
KNOWN='$WORK/known'
STRICT='yes'
API_TARGET='ubuntu@203.0.113.10'
API_PORT='22'
NESTED_HOST='10.0.0.10'
NESTED_USER='ubuntu'
NESTED_PORT='22'
NESTED_KEY='\$HOME/keypair.pem'
ENV
export PAWABASE_CI_SSH_DIR="$WORK"
shim() { "$HERE/../ci/ssh-shim.sh" "$@"; }
last() { tail -n 1; }

echo "the API server (direct)"
out=$(shim -p 22 -o BatchMode=yes -o StrictHostKeyChecking=accept-new ubuntu@203.0.113.10 "set -e; mkdir -p /opt/x && echo 'a b'")
eq "the command arrives as one argument, untouched" "$(last <<<"$out")" "set -e; mkdir -p /opt/x && echo 'a b'"
eq "the target is the one asked for" "$(grep -c '^ubuntu@203.0.113.10$' <<<"$out")" "1"
eq "the runner's key is used" "$(grep -c "^$WORK/key$" <<<"$out")" "1"
eq "the host key is checked as configured (strict)" "$(grep -c '^StrictHostKeyChecking=yes$' <<<"$out")" "1"
eq "the script's own -o options are dropped" "$(grep -c 'accept-new' <<<"$out")" "0"

echo "words that look like options belong to the command"
out=$(shim -p 22 ubuntu@203.0.113.10 bash -s -- /opt/pawabase)
eq "bash -s -- /opt/pawabase reaches the server whole (-s and -- are not eaten)" "$(last <<<"$out")" "bash -s -- /opt/pawabase"
out=$(shim -p 22 ubuntu@203.0.113.10 sh -c 'echo hi' -x)
eq "-c and -x inside the command are kept" "$(last <<<"$out")" "sh -c echo hi -x"

echo "the private server, through the API server"
out=$(shim -p 22 -J ubuntu@203.0.113.10:22 ubuntu@10.0.0.10 bash -s -- /opt/pawabase-data)
eq "the connection goes to the API server" "$(grep -c '^ubuntu@203.0.113.10$' <<<"$out")" "1"
inner=$(last <<<"$out")
case "$inner" in "ssh -i \$HOME/keypair.pem -p 22 "*" ubuntu@10.0.0.10 "*) ok "and runs an ssh there, with the key that is on the API server" ;; *) bad "inner command: $inner" ;; esac
eq "the command to run on the data server survives two shells" "$(bash -c "set -- $inner; echo \"\${@: -1}\"" 2>/dev/null)" "bash -s -- /opt/pawabase-data"
eq "the -J option the script passed is ignored" "$(grep -c -- '-J' <<<"$out")" "0"
out=$(shim -p 22 ubuntu@10.0.0.10 "echo 'quoted \$x' && exit 3")
inner=$(last <<<"$out")
eq "quotes and \$ in the command survive too" "$(bash -c "set -- $inner; echo \"\${@: -1}\"")" "echo 'quoted \$x' && exit 3"

echo; echo "passed $PASS, failed $FAIL"
[ "$FAIL" = 0 ]
