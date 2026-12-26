"""Makes this instance's .env: fresh passwords, an Ed25519 signing pair, and the keys the services use to call each other.

    python3 bin/setup.py                      writes .env; one that exists only gets the values it lacks
    python3 bin/setup.py key service_role     a new API key, signed with the seed in .env, printed once
    python3 bin/setup.py key anon 3600        ... that expires in an hour (default: ten years)

Needs the `cryptography` package; `make env` runs it in a container, so the host needs only Docker.
The services hold the public half (EDGE_PUBLIC_KEYS) and only verify; EDGE_SEED is the private half: keep .env private.
Pawabase Cloud writes the same file itself and keeps the seed to itself, so a Cloud-run instance has no EDGE_SEED at all.
"""

from __future__ import annotations

import base64
import json
import secrets
import sys
import time
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ENV = Path(__file__).resolve().parent.parent / ".env"
SERVICES = ("idhub", "tablo", "storage_api", "flowrun", "control", "realtime", "mail")
#: Services that keep nothing in the database: a key to call the others with, and no password.
KEYED = (*SERVICES, "functions")
ROLES = ("anon", "authenticated", "service_role")
TEN_YEARS = 60 * 60 * 24 * 365 * 10


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def sign(seed: str, kid: str, role: str, ttl: int = TEN_YEARS, sub: str = "") -> str:
    private = Ed25519PrivateKey.from_private_bytes(base64.urlsafe_b64decode(seed + "=="))
    now = int(time.time())
    claims = {"sub": sub, "jti": secrets.token_hex(8), "role": role, "exp": now + ttl, "nbf": now - 5}
    head = b64(json.dumps({"alg": "EdDSA", "typ": "JWT", "kid": kid}, separators=(",", ":")).encode())
    body = b64(json.dumps({k: v for k, v in claims.items() if v}, separators=(",", ":")).encode())
    return f"{head}.{body}.{b64(private.sign(f'{head}.{body}'.encode()))}"


def make() -> dict[str, str]:
    """A new instance. It starts without Flowrun: take it out of PAWABASE_OFF to build flows. One that exists keeps what it runs."""
    token = secrets.token_urlsafe
    private = Ed25519PrivateKey.generate()
    seed = b64(private.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()))
    public = b64(private.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
    kid = f"k{secrets.token_hex(3)}"
    values = {"PROJECT_REF": "local", "PUBLIC_URL": "http://localhost", "ALLOWED_ORIGINS": "http://localhost:43519,http://127.0.0.1:43519", "POSTGRES_PASSWORD": token(24), "REDIS_PASSWORD": token(24),
              "PAWABASE_OFF": "flowrun", "INSTANCE_SECRET": token(32), "ADMIN_TOKEN": token(32), "STORAGE_API_SECRET": token(32)}  # OBJECTS_* (the S3 bucket) are the owner's to fill in
    for name in SERVICES:
        values[f"{name.upper()}_DB_PASSWORD"] = token(24)
    values["LOGS_DB_PASSWORD"] = token(24)
    values["LOGS_TOKEN"] = token(32)  # what the services send their logs with, on the instance's own network
    values["EDGE_PUBLIC_KEYS"] = f"{kid}:{public}"
    values["EDGE_SEED"] = seed
    for name in KEYED:
        values[f"{name.upper()}_SERVICE_KEY"] = sign(seed, kid, "service_role", sub=f"service:{name}")
    values["PUBLISHABLE_KEY"] = sign(seed, kid, "anon", sub="web")
    return values


def missing(env: dict[str, str]) -> dict[str, str]:
    """What a service that is newer than this .env needs. Its key is signed with the seed, so an instance Cloud runs gets it from Cloud."""
    if not env.get("EDGE_SEED"):
        return {}
    values = {f"{name.upper()}_DB_PASSWORD": secrets.token_urlsafe(24) for name in SERVICES}
    kid = env["EDGE_PUBLIC_KEYS"].split(",")[0].split(":")[0]
    values |= {f"{name.upper()}_SERVICE_KEY": sign(env["EDGE_SEED"], kid, "service_role", sub=f"service:{name}") for name in KEYED}
    return {name: value for name, value in values.items() if not env.get(name)}


def main(argv: list[str]) -> int:
    if argv[:1] == ["key"]:
        env = dict(line.split("=", 1) for line in ENV.read_text().splitlines() if "=" in line and not line.startswith("#"))
        role = argv[1] if len(argv) > 1 else "service_role"
        if role not in ROLES or "EDGE_SEED" not in env:
            print(f"role is one of {', '.join(ROLES)}, and .env must hold EDGE_SEED", file=sys.stderr)
            return 1
        print(sign(env["EDGE_SEED"], env["EDGE_PUBLIC_KEYS"].split(":")[0], role, int(argv[2]) if len(argv) > 2 else TEN_YEARS))
        return 0
    if ENV.exists():
        text = ENV.read_text()
        added = missing(dict(line.split("=", 1) for line in text.splitlines() if "=" in line and not line.startswith("#")))
        if added:
            ENV.write_text(text.rstrip("\n") + "\n" + "".join(f"{k}={v}\n" for k, v in added.items()))
        print(f"added to .env: {', '.join(added)}" if added else ".env already has everything; left as it is")
        return 0
    ENV.write_text("".join(f"{k}={v}\n" for k, v in make().items()))
    ENV.chmod(0o600)
    print("wrote .env")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
