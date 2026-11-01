"""A stand-in for the Pawabase image, for testing the deploy scripts without a database. Same commands, same ports, same health routes:

    serve               gateway on :8080 (/health)        worker / scheduler   idle
    agent serve         agent on :8090 (/health)          agent check          exit 0, or 1 when FAKE_CHECK=fail
    version

FAKE_HEALTH=bad (baked into an image at build time) makes /health answer 500: a release that starts but is not healthy.
"""

import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer


def health_file() -> str:
    """A release built from source carries its health in /app/health (see deploy/tests/source.sh)."""
    try:
        return open("/app/health").read().strip()
    except OSError:
        return ""


def serve(port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            bad = (os.environ.get("FAKE_HEALTH") or health_file()) == "bad"
            self.send_response(500 if bad else 200)
            self.end_headers()
            self.wfile.write(b'{"status":"bad"}' if bad else b'{"status":"ok"}')

        def log_message(self, *args):
            pass

    HTTPServer(("0.0.0.0", port), Handler).serve_forever()


def main(argv: list[str]) -> int:
    command = argv[0] if argv else "serve"
    if command == "version":
        print(os.environ.get("FAKE_VERSION", "fake"))
        return 0
    if command == "serve":
        serve(8080)
    if command in ("worker", "scheduler"):
        while True:
            time.sleep(3600)
    if command == "agent":
        sub = argv[1] if len(argv) > 1 else "serve"
        if sub == "serve":
            serve(8090)
        if sub == "check":
            if os.environ.get("FAKE_CHECK") == "fail":
                print('{"ok": false, "database": {"ok": false}}')
                return 1
            print('{"ok": true}')
            return 0
    print(f"unknown command {argv}", file=sys.stderr)
    return 64


sys.exit(main(sys.argv[1:]))
