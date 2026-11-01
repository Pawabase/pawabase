#!/usr/bin/env bash
# A short-lived GitHub token from a GitHub App: sign a JWT with the App's private key, trade it for an installation token that expires in one hour
# and can be limited to chosen repositories and permissions. Nothing long-lived is stored anywhere but the App's private key.
#
#   token.sh [generate]     print the token (outside Actions) or, inside Actions, mask it and write `token` and `expires_at` to $GITHUB_OUTPUT
#   token.sh revoke         invalidate a token now (APP_TOKEN): call it in a final `if: always()` step
#
# Environment:
#   APP_ID                  the App's id (or client id)               required
#   APP_PRIVATE_KEY         the App's private key (PEM); literal "\n" sequences are accepted, for a key pasted onto one line      required
#   INSTALLATION_ID         skip the lookup and use this installation
#   OWNER / REPOSITORY      where the App is installed (default: the repository running the workflow, GITHUB_REPOSITORY); OWNER alone looks up an organization
#   REPOSITORIES            comma-separated repository names the token may touch (default: every repository of the installation)
#   PERMISSIONS             comma-separated name=level pairs to limit the token, e.g. "contents=read,packages=read" (default: all the App has)
#   GITHUB_API_URL          default https://api.github.com (GitHub Enterprise Server, or a test double)
set -Eeuo pipefail

API=${GITHUB_API_URL:-https://api.github.com}
MODE=${1:-generate}

fail() { echo "::error::app-token: $*" >&2; exit 1; }
b64url() { openssl base64 -A | tr '+/' '-_' | tr -d '='; }
need() { command -v "$1" >/dev/null || fail "$1 is required"; }
need openssl; need curl; need python3

# One HTTP call: sets $STATUS and $BODY. Server errors are retried; the credential is passed in a header file, never on the command line.
call() { # method path credential [json]
  local method=$1 path=$2 credential=$3 data=${4:-} headers out try
  headers=$(mktemp); out=$(mktemp)
  printf 'Authorization: Bearer %s\nAccept: application/vnd.github+json\nX-GitHub-Api-Version: 2022-11-28\nUser-Agent: pawabase-app-token\n' "$credential" > "$headers"
  for try in 1 2 3; do
    args=(-sS -o "$out" -w '%{http_code}' -X "$method" -H @"$headers")
    [ -z "$data" ] || args+=(-H 'Content-Type: application/json' --data "$data")
    STATUS=$(curl "${args[@]}" "$API$path" 2>/dev/null) || STATUS=000
    case $STATUS in 5??|000) sleep "$try" ;; *) break ;; esac
  done
  BODY=$(cat "$out"); rm -f "$headers" "$out"
}
field() { python3 -c 'import json,sys; d=json.load(sys.stdin); v=d.get(sys.argv[1], ""); print(v if not isinstance(v, (dict, list)) else "")' "$1" <<<"$BODY" 2>/dev/null || true; }
message() { python3 -c 'import json,sys; print(json.load(sys.stdin).get("message", ""))' <<<"$BODY" 2>/dev/null || true; }

if [ "$MODE" = revoke ]; then
  [ -n "${APP_TOKEN:-}" ] || { echo "app-token: nothing to revoke"; exit 0; }
  call DELETE /installation/token "$APP_TOKEN"
  case $STATUS in 204) echo "app-token: token revoked" ;; 401) echo "app-token: token was already expired or revoked" ;; *) echo "::warning::app-token: revoke answered $STATUS" ;; esac
  exit 0
fi
[ "$MODE" = generate ] || fail "unknown mode '$MODE' (generate or revoke)"

[ -n "${APP_ID:-}" ] || fail "APP_ID is not set"
[ -n "${APP_PRIVATE_KEY:-}" ] || fail "APP_PRIVATE_KEY is not set"

# the key, to a private file for the one openssl call
KEY=$(mktemp); trap 'rm -f "$KEY"' EXIT; chmod 600 "$KEY"
if [[ "$APP_PRIVATE_KEY" == *$'\n'* ]]; then printf '%s\n' "$APP_PRIVATE_KEY" > "$KEY"; else printf '%b\n' "$APP_PRIVATE_KEY" > "$KEY"; fi
openssl rsa -in "$KEY" -check -noout >/dev/null 2>&1 || fail "APP_PRIVATE_KEY is not a valid RSA private key (paste the whole .pem, BEGIN and END lines included)"

# the App's JWT: valid ten minutes at most; issued a minute back to forgive a clock that runs a little fast
now=$(date +%s)
header=$(printf '{"alg":"RS256","typ":"JWT"}' | b64url)
payload=$(printf '{"iat":%d,"exp":%d,"iss":"%s"}' $((now - 60)) $((now + 540)) "$APP_ID" | b64url)
signature=$(printf '%s.%s' "$header" "$payload" | openssl dgst -sha256 -sign "$KEY" -binary | b64url)
JWT="$header.$payload.$signature"

# which installation
if [ -n "${INSTALLATION_ID:-}" ]; then
  installation=$INSTALLATION_ID
else
  repository=${REPOSITORY:-${GITHUB_REPOSITORY:-}}
  if [ -n "$repository" ] && [[ "$repository" == */* ]]; then
    where="/repos/$repository/installation"; label=$repository
  elif [ -n "${OWNER:-}" ]; then
    where="/orgs/$OWNER/installation"; label=$OWNER
  else
    fail "say where the App is installed: INSTALLATION_ID, REPOSITORY (owner/name) or OWNER"
  fi
  call GET "$where" "$JWT"
  case $STATUS in
    200) installation=$(field id) ;;
    401) fail "GitHub rejected the App's JWT ($(message)): check APP_ID and APP_PRIVATE_KEY belong together, and that the runner's clock is right" ;;
    404) fail "the App is not installed on $label (or APP_ID is wrong): install it from the App's settings page" ;;
    *) fail "looking up the installation answered $STATUS: $(message)" ;;
  esac
  [ -n "$installation" ] || fail "the installation lookup returned no id"
fi

# the token, limited to what the caller asked for
body=$(REPOSITORIES="${REPOSITORIES:-}" PERMISSIONS="${PERMISSIONS:-}" python3 - <<'PY'
import json, os
body = {}
repos = [r.strip().split("/")[-1] for r in os.environ["REPOSITORIES"].split(",") if r.strip()]
if repos:
    body["repositories"] = repos
perms = {}
for pair in (p for p in os.environ["PERMISSIONS"].split(",") if p.strip()):
    name, _, level = pair.partition("=")
    perms[name.strip()] = (level or "read").strip()
if perms:
    body["permissions"] = perms
print(json.dumps(body))
PY
)
call POST "/app/installations/$installation/access_tokens" "$JWT" "$body"
case $STATUS in
  201) ;;
  401) fail "GitHub rejected the App's JWT ($(message))" ;;
  403|422) fail "GitHub refused the token request ($STATUS): $(message). A permission or repository asked for may not be granted to the App" ;;
  404) fail "installation $installation was not found: $(message)" ;;
  *) fail "creating the token answered $STATUS: $(message)" ;;
esac
token=$(field token); expires=$(field expires_at)
[ -n "$token" ] || fail "GitHub answered without a token"

if [ -n "${GITHUB_OUTPUT:-}" ]; then
  echo "::add-mask::$token"
  { echo "token=$token"; echo "expires_at=$expires"; echo "installation_id=$installation"; } >> "$GITHUB_OUTPUT"
  echo "app-token: token for installation $installation, expires $expires"
else
  echo "app-token: expires $expires" >&2
  printf '%s\n' "$token"
fi
