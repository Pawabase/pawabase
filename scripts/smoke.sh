#!/usr/bin/env bash
# Smoke-test a running Pawabase: an environment made with the server's own command, a resource defined with its secret key, and data
# written and read through the public entry point with its publishable key.
#
#   scripts/smoke.sh [gateway url]
#   COMPOSE="docker compose -f docker-compose.dev.yml" scripts/smoke.sh     # when the stack is not the default file
set -euo pipefail
GATEWAY=${1:-http://127.0.0.1:8080}
COMPOSE=${COMPOSE:-docker compose}
ENV="smoke$(date +%s)"

# The server prints log lines before the JSON of a command's answer; read from the first line that starts it.
json() {
  python3 -c "
import json, sys
text = sys.stdin.read()
lines = text.splitlines()
start = next(i for i, line in enumerate(lines) if line[:1] in '[{')
d = json.loads('\n'.join(lines[start:]))
print($1)"
}
pb() { $COMPOSE exec -T pawabase python -m pawabase_server "$@"; }
manage() {  # manage METHOD PATH [JSON]: the management plane, through the public entry point, with the environment's secret key
  curl -sS -f -X "$1" "$GATEWAY$2" -H "apikey: $SECRET" -H "content-type: application/json" ${3:+-d "$3"}
}

echo "public status"
curl -sS -f "$GATEWAY/v1/status" | python3 -c 'import json,sys; assert json.load(sys.stdin)["ok"]'

echo "environment $ENV"
PROJECT=$(pb project list | json 'next(p for p in d if p.get("is_default"))["id"]')
CREATED=$(pb env create "$ENV" --project "$PROJECT")
KEY=$(printf '%s' "$CREATED" | json 'd["keys"]["publishable"]')
SECRET=$(printf '%s' "$CREATED" | json 'd["keys"]["secret"]')
NAME=$(printf '%s' "$CREATED" | json 'd["key"]')   # the installation-wide name: the project's name is part of it unless it is the default project
manage POST "/platform/v1/envs/$NAME/resources" \
  '{"name": "notes", "fields": [{"name": "text", "type": "string", "required": true}], "operations": {"list": {"enabled": true, "policy": "public"}, "create": {"enabled": true, "policy": "public"}}}' >/dev/null
manage POST "/platform/v1/envs/$NAME/resources/notes/migrate" >/dev/null

echo "data through the public entry point"
curl -sS -f -X POST "$GATEWAY/rest/v1/notes" -H "apikey: $KEY" -H "content-type: application/json" -d '{"text": "hello"}' >/dev/null
curl -sS -f "$GATEWAY/rest/v1/notes" -H "apikey: $KEY" | python3 -c 'import json,sys; assert json.load(sys.stdin)["data"][0]["text"] == "hello"'
code=$(curl -sS -o /dev/null -w '%{http_code}' "$GATEWAY/rest/v1/notes")
[ "$code" = 401 ] || { echo "a request without a key answered $code"; exit 1; }

echo "sign-up through the public entry point"
curl -sS -f -X POST "$GATEWAY/auth/v1/signup" -H "apikey: $KEY" -H "content-type: application/json" \
  -d '{"email": "smoke@example.com", "password": "Sm0ke!pass"}' >/dev/null

echo "smoke test passed"
