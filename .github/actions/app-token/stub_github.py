"""A stand-in for the part of GitHub's API the token script uses, for token.sh's test. It checks the App's JWT for real: RS256 signature (with
openssl and the App's public key), issuer, and that it was issued in the past and expires within ten minutes."""

import base64
import json
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

PUBLIC_KEY, APP_ID, PORT_FILE, LOG = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
INSTALLED = {"acme/shop": 42}  # repositories the App is installed on
ISSUED = {}  # token -> still valid


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def jwt_problem(token):
    try:
        header, payload, signature = token.split(".")
        claims = json.loads(unb64(payload))
        with tempfile.NamedTemporaryFile() as sig, tempfile.NamedTemporaryFile() as data:
            sig.write(unb64(signature))
            sig.flush()
            data.write(f"{header}.{payload}".encode())
            data.flush()
            checked = subprocess.run(
                [
                    "openssl",
                    "dgst",
                    "-sha256",
                    "-verify",
                    PUBLIC_KEY,
                    "-signature",
                    sig.name,
                    data.name,
                ],
                capture_output=True,
            )
        if checked.returncode != 0:
            return "bad signature"
        if json.loads(unb64(header)) != {"alg": "RS256", "typ": "JWT"}:
            return "bad header"
        now = time.time()
        if str(claims.get("iss")) != APP_ID:
            return "wrong issuer"
        if not (claims["iat"] <= now and claims["exp"] > now and claims["exp"] - now <= 600):
            return "bad times"
    except Exception as error:  # noqa: BLE001
        return f"malformed: {error}"
    return None


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body=None):
        raw = json.dumps(body).encode() if body is not None else b""
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def handle_any(self):
        credential = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length) or b"null") if length else None
        with open(LOG, "a") as log:
            log.write(
                json.dumps(
                    {
                        "method": self.command,
                        "path": self.path,
                        "body": body,
                        "ua": self.headers.get("User-Agent"),
                    }
                )
                + "\n"
            )
        if self.path.startswith("/installation/token") and self.command == "DELETE":
            if ISSUED.get(credential):
                ISSUED[credential] = False
                return self.reply(204)
            return self.reply(401, {"message": "Bad credentials"})
        if problem := jwt_problem(credential):
            return self.reply(
                401, {"message": f"A JSON web token could not be decoded ({problem})"}
            )
        if self.command == "GET" and self.path.startswith("/repos/"):
            repo = self.path.removeprefix("/repos/").removesuffix("/installation")
            return (
                self.reply(200, {"id": INSTALLED[repo]})
                if repo in INSTALLED
                else self.reply(404, {"message": "Not Found"})
            )
        if self.command == "POST" and self.path == "/app/installations/42/access_tokens":
            if body and "dangerous" in (body.get("permissions") or {}):
                return self.reply(
                    422,
                    {"message": "The permissions requested are not granted to this installation."},
                )
            token = f"ghs_test{len(ISSUED):04d}"
            ISSUED[token] = True
            return self.reply(201, {"token": token, "expires_at": "2099-01-01T01:00:00Z"})
        self.reply(404, {"message": "Not Found"})

    do_GET = do_POST = do_DELETE = handle_any

    def log_message(self, *args):
        pass


server = HTTPServer(("127.0.0.1", 0), Handler)
with open(PORT_FILE, "w") as port_file:
    port_file.write(str(server.server_address[1]))
server.serve_forever()
