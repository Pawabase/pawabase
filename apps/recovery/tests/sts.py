"""Stands in for AWS's sign-in: swaps the token for a key that lapses after 20 seconds, and says each time it did."""

import datetime as dt
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs


class Sts(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        form = parse_qs(self.rfile.read(int(self.headers["content-length"])).decode())
        right = form["Action"] == ["AssumeRoleWithWebIdentity"] and form["WebIdentityToken"] == ["the-projects-token"] and form["RoleArn"] == ["arn:aws:iam::1:role/past"]
        print("key given" if right else f"refused {form}", flush=True)
        until = (dt.datetime.now(dt.UTC) + dt.timedelta(seconds=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
        body = f"""<AssumeRoleWithWebIdentityResponse xmlns="https://sts.amazonaws.com/doc/2011-06-15/"><AssumeRoleWithWebIdentityResult><Credentials>
<AccessKeyId>test</AccessKeyId><SecretAccessKey>testtest</SecretAccessKey><SessionToken></SessionToken><Expiration>{until}</Expiration></Credentials>
</AssumeRoleWithWebIdentityResult></AssumeRoleWithWebIdentityResponse>""".encode()
        self.send_response(200 if right else 403)
        self.send_header("content-type", "text/xml")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_: object) -> None:
        pass


HTTPServer(("0.0.0.0", 80), Sts).serve_forever()
