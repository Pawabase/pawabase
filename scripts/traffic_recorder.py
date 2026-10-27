"""pytest plugin: record every ASGI exchange (method, path, request and response bodies) as JSON lines.

Used to learn what the API really answers; see tests/platform/contract_exerciser.py and scripts/build_api_contracts.py.
"""

import json
import os

import httpx

OUT = os.environ["PAWABASE_TRAFFIC_OUT"]
_orig = httpx.ASGITransport.handle_async_request


async def handle(self, request):
    body = request.content if hasattr(request, "_content") else b""
    try:
        body = await request.aread()
    except Exception:
        body = b""
    resp = await _orig(self, request)
    await resp.aread()
    try:
        rec = {
            "method": request.method,
            "path": request.url.path,
            "query": request.url.query.decode(),
            "ctype": request.headers.get("content-type", ""),
            "req": body.decode("utf8", "replace")[:20000],
            "status": resp.status_code,
            "rtype": resp.headers.get("content-type", ""),
            "resp": resp.content.decode("utf8", "replace")[:40000],
        }
        with open(OUT, "a") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass
    return resp


httpx.ASGITransport.handle_async_request = handle
