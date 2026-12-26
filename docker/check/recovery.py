"""docker/vm/recovery.sh on a running server, as Cloud uses it: on, a restore, its undo, a server that restarts halfway, a moment that was not kept, off.

    python3 docker/check/recovery.py postgres | sqlite      with the server in /opt/pawabase, notes made by smoke.py, and a store on port 8333
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import time
import urllib.request

ENGINE = sys.argv[1]
HOME = "/opt/pawabase"
SETTINGS = """RECOVERY_BUCKET=past
RECOVERY_PREFIX=project-one
RECOVERY_REGION=us-east-1
RECOVERY_DAYS=7
RECOVERY_ENDPOINT=http://172.17.0.1:8333
RECOVERY_ACCESS_KEY=test
RECOVERY_SECRET_KEY=testtest
RECOVERY_TICK=5
"""


def script(*words: str, given: str | None = None) -> str:
    return sh(f"bash docker/vm/recovery.sh {' '.join(words)}", given)


def sh(command: str, given: str | None = None) -> str:
    done = subprocess.run(["bash", "-c", command], cwd=HOME, input=given, text=True, capture_output=True)
    if done.returncode:
        sys.exit(f"{command}\n{done.stdout}\n{done.stderr}")
    return done.stdout.strip()


def sql(statement: str) -> str:
    if ENGINE == "postgres":
        return sh('docker exec -i "$(docker ps -qf name=pawabase-instance-db)" psql -XqAt -p 24583 -U postgres -d pawabase', statement)
    code = "import sqlite3, sys; c = sqlite3.connect('/data/sqlite/public.db', timeout=20); print('\\n'.join(str(r[0]) for r in c.execute(sys.stdin.read()))); c.commit()"
    return sh(f'docker exec -i pawabase /srv/apps/tablo/.venv/bin/python -c "{code}"', statement)


def titles() -> list[str]:
    return sorted(sql("SELECT title FROM notes").splitlines())


def status() -> tuple[dict, dict]:
    lines = script("status").splitlines()
    return json.loads(lines[0]), json.loads(lines[1])


def until(what: str, true, seconds: int = 240) -> None:
    end = time.time() + seconds
    while not true():
        if time.time() > end:
            sys.exit(f"{what}: not after {seconds} s. {status()}")
        time.sleep(1)
    print(f"{what}")


def kept(moment: str) -> bool:
    return any(r["from"] <= moment <= r["to"] for r in status()[0]["ranges"])


def moment() -> str:
    time.sleep(2)
    now = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    time.sleep(2)
    return now


def go_back(to: str) -> dict:
    script("restore", to)
    until("restore ended", lambda: status()[1]["state"] != "running", 420)
    return status()[1]


def answers() -> None:
    assert urllib.request.urlopen("http://localhost/status", timeout=10).status == 200


assert status()[0]["on"] is False
script("on", given=SETTINGS)
until("the first copy is made", lambda: status()[0]["ranges"])
was, good = titles(), moment()
assert was
until("the moment is kept", lambda: kept(good))
sql("DELETE FROM notes")
assert titles() == []

print("== back to before the mistake")
end = go_back(good)
print(end)
assert end["state"] == "done" and titles() == was, titles()
answers()
subprocess.run([sys.executable, "docker/check/smoke.py", "find", *os.environ.get("WITH", "").split()], check=True)

print("== and undone")
end = go_back(end["undo"])
assert end["state"] == "done" and titles() == [], titles()
answers()

print("== a moment that was not kept changes nothing")
end = go_back("2026-01-01T00:00:00Z")
assert end["state"] == "failed" and "can't go back" in end["error"], end
answers()

print("== the server restarts just after the data was swapped")
script_state = json.dumps({"state": "running", "step": "Putting it in place", "moment": good, "since": 0})
tool = "docker exec pawabase-recovery python3 -m recovery"
print(sh(f"{tool} rebuild {good}"))
stop = "docker stop -t 30 pawabase" if ENGINE == "sqlite" else ". docker/vm/lib.sh; $COMPOSE stop -t 20 $($COMPOSE config --services | grep -vx -e db -e cache)"
sh(stop)
sh(f"{tool} end")
if ENGINE == "postgres":
    sh(". docker/vm/lib.sh; $COMPOSE stop -t 60 db")
sh(f"{tool} swap; touch recovery.touched; cat > recovery.json", script_state)
sh("bash docker/vm/start.sh")
assert status()[1]["state"] == "failed" and titles() == [], (status(), titles())
answers()
until("a new history was begun", lambda: status()[0]["ranges"] and status()[0]["problem"] is None and not subprocess.run(["bash", "-c", "docker exec pawabase-recovery test -e /state/paused"]).returncode == 0)

script("off")
assert status()[0]["on"] is False
if ENGINE == "postgres":
    assert sql("SELECT count(*) FROM pg_replication_slots") == "0"
answers()
print("all good")
