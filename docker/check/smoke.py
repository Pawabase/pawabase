"""Uses a running instance the way an app does, through its gateway. Standard library only.

    smoke.py make    signs a person up, makes a table and a bucket, writes to both, and has a function (or, with "flows", a flow) do its part
    smoke.py find    the same person, row and file are still there (after an update), and everything `make` does still works

Add "functions" and "flows" for the parts it runs, "studio" to open Studio, "mail" when it has Mail. ROWS is how many rows an earlier `make` left when it was not asked for the same parts.
SECRET_KEY and PUBLISHABLE_KEY are the instance's own keys; URL is its address (default http://localhost).
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request

URL = os.environ.get("URL", "http://localhost")
SECRET, PUBLIC = os.environ["SECRET_KEY"], os.environ["PUBLISHABLE_KEY"]
PERSON = {"email": "ada@example.com", "password": "Correct-horse-1"}
failed: list[str] = []


def call(method: str, path: str, body=None, *, key: str = SECRET, token: str = "", raw: bytes | None = None, accept: int = 60) -> tuple[int, object]:
    headers = {"apikey": key, **({"authorization": f"Bearer {token}"} if token else {})}
    data = raw if raw is not None else json.dumps(body).encode() if body is not None else None
    if data is not None:
        headers["content-type"] = "text/plain" if raw is not None else "application/json"
    try:
        with urllib.request.urlopen(urllib.request.Request(URL + path, data, headers, method=method), timeout=accept) as reply:
            status, text = reply.status, reply.read()
    except urllib.error.HTTPError as error:
        status, text = error.code, error.read()
    except (urllib.error.URLError, TimeoutError) as error:
        status, text = 0, str(error).encode()
    try:
        return status, json.loads(text)
    except ValueError:
        return status, text


def check(name: str, ok: bool, answer: object = "") -> None:
    print("ok  " if ok else "FAIL", name, "" if ok else str(answer)[:400])
    if not ok:
        failed.append(name)


def rows(answer: tuple[int, object]) -> list[dict]:
    return answer[1].get("data", []) if isinstance(answer[1], dict) else []


def make(suffix: str) -> None:
    table, bucket = f"notes{suffix}", f"files{suffix}".replace("_", "-")
    fields = [{"name": "title", "type": "string"}]
    answer = call("POST", "/rest/v1/manage/resources", {"name": table, "fields": fields, "operations": {o: {"enabled": True, "policy": "authenticated"} for o in ("get", "list", "create")}})
    check("make a table", answer[0] < 300, answer)
    answer = call("POST", f"/rest/v1/manage/resources/{table}/migrate")
    check("apply it", answer[0] in range(200, 300), answer)
    person = {**PERSON, "email": f"ada{suffix}@example.com"}
    answer = call("POST", "/auth/v1/signup", person, key=PUBLIC)
    check("sign up", answer[0] in range(200, 300), answer)
    token = sign_in(person)
    answer = call("POST", f"/rest/v1/{table}", {"title": "first"}, key=PUBLIC, token=token)
    check("write a row as that person", answer[0] in range(200, 300), answer)
    answer = call("GET", f"/rest/v1/{table}", key=PUBLIC)
    check("a stranger may not read it", answer[0] in (401, 403), answer)
    answer = call("POST", "/storage/v1/manage/buckets", {"name": bucket})
    check("make a bucket", answer[0] in range(200, 300), answer)
    answer = call("PUT", f"/storage/v1/object/{bucket}/a.txt", raw=b"hello")
    check("upload a file", answer[0] in range(200, 300), answer)
    if "functions" in sys.argv:
        function(suffix, table)
    if "flows" in sys.argv:
        flow_of(suffix, table)
    find(suffix, wanted())


def wanted() -> int:
    return 1 + 3 * ("functions" in sys.argv) + ("flows" in sys.argv)


FUNCTION = """import { ulid } from "ulid";

export default async (request, { admin, trigger, event }) => {
  if (trigger.kind === "event" && event.data.record.title !== "first") return new Response(null, { status: 204 });
  const { error } = await admin.from("TABLE").create({ title: trigger.kind + " " + ulid() });
  if (error) throw error;
  return Response.json({ by: trigger.kind });
};
"""


def function(suffix: str, table: str) -> None:
    """One with an npm package that writes a row when it is called, and another when a row is added."""
    name = f"note{suffix}".replace("_", "-")
    answer = call("POST", "/functions/v1/manage/functions", {"name": name, "source": FUNCTION.replace("TABLE", table)}, accept=120)
    check("deploy a function", answer[0] == 201, answer)
    answer = call("PATCH", f"/functions/v1/manage/functions/{name}", {"admin": True})
    check("let it write", answer[0] in range(200, 300), answer)
    answer = call("POST", f"/functions/v1/{name}", {}, key=PUBLIC)
    check("call it", answer == (200, {"by": "call"}), answer)
    answer = call("POST", f"/functions/v1/manage/functions/{name}/triggers", {"kind": "event", "event": f"{table}.created"})
    check("run it when a row is added", answer[0] == 201, answer)
    answer = call("POST", f"/rest/v1/{table}", {"title": "first"})
    check("add one", answer[0] in range(200, 300), answer)


def flow_of(suffix: str, table: str) -> None:
    flow = {"name": f"log{suffix}", "definition": {
        "nodes": [{"id": "t", "data": {"block": "trigger.http", "config": {}}},
                  {"id": "w", "data": {"block": "resource.create", "config": {"resource": table, "data": {"title": "from a flow"}}}}],
        "edges": [{"id": "e", "source": "t", "target": "w"}]}}
    answer = call("POST", "/flows/v1/manage/flows", flow)
    check("make a flow", answer[0] in range(200, 300), answer)
    answer = call("POST", f"/flows/v1/log{suffix}", {})
    check("run it", answer[0] in range(200, 300), answer)


def sign_in(person: dict) -> str:
    answer = call("POST", "/auth/v1/token", {"grant_type": "password", **person}, key=PUBLIC)
    token = answer[1].get("access_token", "") if isinstance(answer[1], dict) else ""
    check("sign in", bool(token), answer)
    return token


def find(suffix: str, wanted: int) -> None:
    token = sign_in({**PERSON, "email": f"ada{suffix}@example.com"})
    for _ in range(15):  # a flow or a function may be a moment behind
        answer = call("GET", f"/rest/v1/notes{suffix}", key=PUBLIC, token=token)
        if len(rows(answer)) >= wanted:
            break
        time.sleep(1)
    check("read the rows", len(rows(answer)) == wanted, answer)
    answer = call("GET", f"/storage/v1/object/files{suffix.replace('_', '-')}/a.txt")
    check("read the file", answer == (200, b"hello"), answer)


def studio() -> None:
    """What Studio opens with, through the gateway as on Pawabase Cloud. Its key is a short one."""
    key = os.environ["STUDIO_KEY"]
    status, answer = call("GET", "/studio/session", key=key)
    check("Studio opens", status == 200 and answer.get("engine", {}).get("engine") == "postgres", (status, answer))
    request = urllib.request.Request(URL + "/studio/api/batch", json.dumps({"calls": ["/studio/api/platform/keys", "/studio/api/auth/users", "/logs/v1/overview?minutes=60&each=1", "/studio/api/platform/policies"]}).encode(),
                                     {"apikey": key, "authorization": f"Bearer {key}", "content-type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=60) as reply:
        answers = [json.loads(line) for line in reply.read().splitlines()]
    check("Studio reads", len(answers) == 4 and all(a["status"] == 200 for a in answers), answers)


def mail(wanted: bool) -> None:
    status, answer = call("GET", "/mail/v1/manage/mail/config")
    check("Mail answers" if wanted else "Mail is not there, as expected", (status == 200) if wanted else status >= 400, (status, answer))
    check("secrets work either way", call("GET", "/mail/v1/manage/secrets")[0] == 200)


if __name__ == "__main__":
    what = sys.argv[1]
    if what == "find":
        find("", int(os.environ.get("ROWS") or wanted()))
        make("_later")
    else:
        make("")
    if "studio" in sys.argv:
        studio()
        mail("mail" in sys.argv)
    for service in ("idhub", "tablo", "storage_api", "realtime", "control", "logs", *(["functions"] if "functions" in sys.argv else []), *(["flowrun"] if "flows" in sys.argv else [])):
        check(f"{service} is healthy", call("GET", f"/healthz/{service}")[0] == 200)
    print("FAILED: " + ", ".join(failed) if failed else "all good")
    sys.exit(bool(failed))
