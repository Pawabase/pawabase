#!/usr/bin/env bash
# The real thing, in about a minute: a database, a store and this container. Changes are made, the past is rebuilt and put in place, and undone again.
#   apps/recovery/tests/live.sh postgres | sqlite      IMAGE=pawabase/recovery:dev
set -euo pipefail
ENGINE="$1"; IMAGE="${IMAGE:-pawabase/recovery:dev}"; R="recovery-live-$ENGINE"
clean() { docker rm -fv "$R-sts" "$R-store" "$R-db" "$R" >/dev/null 2>&1 || true; docker volume rm "$R-data" "$R-functions" "$R-state" >/dev/null 2>&1 || true; docker network rm "$R" >/dev/null 2>&1 || true; }
trap 'code=$?; [ $code = 0 ] || docker logs --tail 40 "$R" 2>&1; clean; exit $code' EXIT
clean; docker network create "$R" >/dev/null
say() { printf '%s %s\n' "$(date -u +%T)" "$*"; }
rec() { docker exec "$R" python3 -m recovery "$@"; }
moment() { sleep 2; date -u +%Y-%m-%dT%H:%M:%SZ; sleep 2; }
same() { [ "$1" = "$2" ] || { echo "expected '$2', found '$1'"; exit 1; }; }

docker run -d --name "$R-store" --network "$R" --entrypoint sh chrislusf/seaweedfs:latest -c \
  'echo "{\"identities\":[{\"name\":\"t\",\"credentials\":[{\"accessKey\":\"test\",\"secretKey\":\"testtest\"}],\"actions\":[\"Admin\",\"Read\",\"Write\",\"List\"]}]}" > /s3.json; exec weed server -dir=/tmp -s3 -s3.config=/s3.json -ip.bind=0.0.0.0' >/dev/null
docker run -d --name "$R-sts" --network "$R" -v "$(cd "$(dirname "$0")" && pwd)/sts.py:/sts.py:ro" --entrypoint python3 "$IMAGE" -u /sts.py >/dev/null
settings=(-e "RECOVERY_ENGINE=$ENGINE" -e RECOVERY_DAYS=7 -e RECOVERY_BUCKET=past -e RECOVERY_PREFIX=one -e "RECOVERY_ENDPOINT=http://$R-store:8333" -e RECOVERY_ROLE_ARN=arn:aws:iam::1:role/past
  -e RECOVERY_TOKEN=the-projects-token -e "RECOVERY_STS_ENDPOINT=http://$R-sts" -e RECOVERY_TICK="${TICK:-4}" -e POSTGRES_PASSWORD=secret -e "RECOVERY_DB_HOST=$R-db" -v "$R-state:/state" -v "$R-functions:/functions" --memory 512m)
files() { docker run --rm -i -v "$R-data:/data" -v "$R-functions:/functions" --entrypoint python3 "$IMAGE" -c "$1"; }
make_functions() { files "
import sqlite3, os
os.makedirs('$1', exist_ok=True); c = sqlite3.connect('$1/functions.db'); c.execute('PRAGMA journal_mode=WAL')
c.executescript('CREATE TABLE functions(name TEXT); CREATE TABLE jobs(state TEXT); INSERT INTO functions VALUES (\"hello\"); INSERT INTO jobs VALUES (\"waiting\"), (\"done\")')"; }
if [ "$ENGINE" = postgres ]; then
  docker run -d --name "$R-db" --network "$R" -e POSTGRES_PASSWORD=secret -e POSTGRES_DB=pawabase -e PGPORT=24583 -v "$R-data:/var/lib/postgresql/data" pgvector/pgvector:pg16 postgres -c max_connections=300 >/dev/null
  until docker exec "$R-db" psql -h 127.0.0.1 -U postgres -d pawabase -qc 'SELECT 1' >/dev/null 2>&1; do sleep 1; done
  sql() { docker exec -i "$R-db" psql -XqAt -U postgres -d pawabase -c "$1"; }
  settings+=(-v "$R-data:/var/lib/postgresql/data"); FUNCTIONS=/functions
  stopped() { docker stop "$R-db" >/dev/null; }; started() { docker start "$R-db" >/dev/null; until docker exec "$R-db" psql -h 127.0.0.1 -U postgres -d pawabase -qc 'SELECT 1' >/dev/null 2>&1; do sleep 0.5; done; }
else
  files "import os; os.makedirs('/data/sqlite')"
  sql() { files "
import sqlite3; c = sqlite3.connect('/data/sqlite/public.db', timeout=20); c.execute('PRAGMA journal_mode=WAL')
print('\n'.join('|'.join(map(str, r)) for r in c.execute('''$1'''))); c.commit()"; }
  settings+=(-v "$R-data:/data"); FUNCTIONS=/data/functions
  stopped() { :; }; started() { :; }
fi
make_functions "$FUNCTIONS"
sql "CREATE TABLE notes (title text)" >/dev/null; sql "INSERT INTO notes VALUES ('before the first copy')" >/dev/null
until [[ "$(docker exec "$R-store" sh -c 'echo "s3.bucket.create -name past" | timeout 10 weed shell 2>&1' || true)" == *"bucket past"* ]]; do sleep 1; done
say "the container starts"
docker run -d --name "$R" --network "$R" "${settings[@]}" "$IMAGE" >/dev/null
until [[ "$(rec status 2>/dev/null)" == *'"from"'* ]]; do sleep 1; done; say "$(rec status)"
sql "INSERT INTO notes VALUES ('kept')" >/dev/null; good="$(moment)"
sql "DELETE FROM notes" >/dev/null; sql "INSERT INTO notes VALUES ('a mistake')" >/dev/null
say "back to $good"
began=$SECONDS; until rec rebuild "$good"; do sleep 2; [ $((SECONDS - began)) -lt 40 ]; done; say "rebuilt"
same "$(sql 'SELECT title FROM notes')" "a mistake"   # the project went on
sql "INSERT INTO notes VALUES ('at the last second')" >/dev/null; end="$(rec end)"; say "$end"; away=$SECONDS; stopped; rec swap; started; rec tidy; rec begin; say "in place, away for $((SECONDS - away)) s"
same "$(sql 'SELECT title FROM notes ORDER BY 1' | tr '\n' ',')" "before the first copy,kept,"
same "$(files "import sqlite3; c = sqlite3.connect('$FUNCTIONS/functions.db'); print(c.execute('SELECT name FROM functions').fetchall(), c.execute('SELECT state FROM jobs').fetchall())")" "[('hello',)] [('done',)]"
sql "INSERT INTO notes VALUES ('after')" >/dev/null
until [ "$(rec status | grep -o '"from"' | wc -l)" -ge 2 ]; do sleep 1; done; say "$(rec status)"
undo="$(echo "$end" | sed 's/.*"until": "\([^"]*\)".*/\1/')"; say "and undone: back to $undo"
rec rebuild "$undo"; rec end >/dev/null; stopped; rec swap; started
same "$(sql 'SELECT title FROM notes ORDER BY 1' | tr '\n' ',')" "a mistake,at the last second,"
say "a restore that does not work out is put back"
stopped; rec undo; started; rec begin
same "$(sql 'SELECT title FROM notes ORDER BY 1' | tr '\n' ',')" "after,before the first copy,kept,"
given="$(docker logs "$R-sts" 2>&1 | grep -c "key given")"; say "$given keys given"; [ "$given" -ge 2 ]; [ -z "$(docker logs "$R-sts" 2>&1 | grep refused)" ]
docker stats --no-stream --format 'memory {{.MemUsage}}' "$R"; say "all good"
