#!/usr/bin/env bash
# An `ssh` for the CI runner, put first in PATH by ssh-setup.sh so the deploy scripts need no changes. It does two things they cannot:
#   - logs in with the runner's key (the repository secret PRIVATE_SSH_KEY), whatever the script asked for;
#   - reaches a server that has no public address THROUGH the API server, using the key that lives on the API server (data.ssh_key_on_api):
#     the command is run by an ssh that is itself run on the API server.
# Options the scripts pass (-p, -o ..., -J ...) are read and replaced by the runner's own; the target and the command are kept.
set -Eeuo pipefail
DIR=${PAWABASE_CI_SSH_DIR:?run deploy/ci/ssh-setup.sh first}
# shellcheck disable=SC1091
. "$DIR/env"

port="" target="" cmd=()
while [ $# -gt 0 ]; do
  if [ -n "$target" ]; then cmd+=("$1"); shift; continue; fi   # after the target, everything is the command, untouched (it may contain -s, --, -c ...)
  case "$1" in
    -p) port=$2; shift 2 ;;
    -o|-i|-J|-F|-l|-L|-R|-D|-W|-b|-c|-m|-E|-S) shift 2 ;;
    -[A-Za-z]*) shift ;;
    *) target=$1; shift ;;
  esac
done
host=${target#*@}
[ -n "$target" ] || { echo "ssh-shim: no target" >&2; exit 255; }

base=(-i "$KEY" -F /dev/null -o BatchMode=yes -o IdentitiesOnly=yes -o UserKnownHostsFile="$KNOWN" -o StrictHostKeyChecking="$STRICT" -o ConnectTimeout=20 -o ServerAliveInterval=15)

if [ -n "${NESTED_HOST:-}" ] && [ "$host" = "$NESTED_HOST" ]; then
  # run on the API server: an ssh to the private server with the key that is on that server. The command is quoted once for the API server's shell.
  inner="ssh -i $NESTED_KEY -p ${port:-$NESTED_PORT} -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=20 -o ServerAliveInterval=15 $NESTED_USER@$NESTED_HOST"
  if [ ${#cmd[@]} -gt 0 ]; then inner="$inner $(printf '%q' "${cmd[*]}")"; fi
  exec "$REAL_SSH" "${base[@]}" -p "$API_PORT" "$API_TARGET" "$inner"
fi
if [ ${#cmd[@]} -gt 0 ]; then exec "$REAL_SSH" "${base[@]}" -p "${port:-22}" "$target" "${cmd[*]}"; fi
exec "$REAL_SSH" "${base[@]}" -p "${port:-22}" "$target"
