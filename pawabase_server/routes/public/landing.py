"""The minimal browser signpost for a Pawabase API plane."""

from __future__ import annotations

from pathlib import Path

from sillo import HttpContext, SilloApp, file, html

from pawabase_server.settings import Settings


MASCOT = Path(__file__).resolve().parents[2] / "assets/mo-coding.png"

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex"><title>Pawabase API plane</title>
<style>
  :root { color-scheme:dark; } * { box-sizing:border-box; } body { display:grid; place-items:center; min-height:100vh; margin:0; background:#111016; color:#e9e6f0; font:14px/1.4 Inter,ui-sans-serif,system-ui,sans-serif; }
  main { display:grid; justify-items:center; gap:8px; padding:32px; } img { display:block; width:min(62vw,390px); height:auto; } p { display:flex; align-items:center; gap:7px; margin:0; color:#aaa6b5; font-size:12px; } i { width:6px; height:6px; background:#77cf9a; }
</style></head><body><main><img src="/pawabase-runtime.png" alt="Mo coding at a laptop"><p><i aria-hidden="true"></i>API plane healthy</p></main></body></html>"""


def register(app: SilloApp, settings: Settings) -> None:
    @app.get("/pawabase-runtime.png", exclude_from_schema=True)
    async def mascot(ctx: HttpContext):
        return file(str(MASCOT), headers={"cache-control": "public, max-age=86400"})

    @app.get("/", exclude_from_schema=True)
    async def landing(ctx: HttpContext):
        return html(PAGE)
