"""The browser signpost for a Pawabase API plane: a plain page saying there is nothing to see here."""

from __future__ import annotations

from sillo import HttpContext, SilloApp, html

from pawabase_server.settings import Settings

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><title>Pawabase</title>
<style>
  :root { color-scheme:light dark; } * { box-sizing:border-box; }
  body { display:grid; place-items:center; min-height:100vh; margin:0; background:#fff; color:#17151c; font:15px/1.5 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif; }
  main { max-width:420px; padding:32px; text-align:center; } h1 { margin:0 0 8px; font-size:18px; font-weight:600; } p { margin:0; color:#6b6775; }
  @media (prefers-color-scheme:dark) { body { background:#111016; color:#e9e6f0; } p { color:#aaa6b5; } }
</style></head><body><main><h1>Nothing to see here</h1><p>This is a Pawabase API server. There is no website at this address; applications talk to it directly.</p></main></body></html>"""


def register(app: SilloApp, settings: Settings) -> None:
    @app.get("/", exclude_from_schema=True)
    async def landing(ctx: HttpContext):
        return html(PAGE)
