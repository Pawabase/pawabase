"""Makes the first environment and each service's own secret key in kessi (the platform does this when it creates an instance), and writes
the keys to .env.services. Run once kessi is up:  python3 deploy/bootstrap.py"""

import json
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
KESSI = "http://127.0.0.1:38471/platform/v1"
SERVICES = ["kessi", "tablo", "pingr", "binx", "hustl", "nesto", "mindr", "tendo"]
env = dict(line.split("=", 1) for line in (ROOT / ".env").read_text().splitlines() if "=" in line and not line.startswith("#"))


def post(path: str, body: dict) -> dict:
    headers = {"x-kessi-admin": env["ADMIN_TOKEN"].strip(), "content-type": "application/json"}
    with urllib.request.urlopen(urllib.request.Request(KESSI + path, json.dumps(body).encode(), headers)) as reply:
        return json.load(reply)


try:
    post("/envs", {"name": "production", "project_name": env.get("PROJECT_REF", "local")})
except urllib.error.HTTPError as exc:
    if exc.code != 409:  # it is already there
        raise
out = {}
for service in SERVICES:
    out[f"{service.upper()}_SERVICE_KEY"] = post("/envs/production/keys", {"name": f"service:{service}", "role": "secret", "environments": "all"})["key"]
out["PUBLISHABLE_KEY"] = post("/envs/production/keys", {"name": "web app", "role": "publishable", "environments": "all"})["key"]
(ROOT / ".env.services").write_text("".join(f"{k}={v}\n" for k, v in out.items()))
print("wrote", ", ".join(out), "to .env.services")
