"""Writes the banner and the Nobus badge into dist/ as SVG (and PNG with --png)."""
from pathlib import Path

from . import banner, hosted
from .theme import DIST

# name -> (file text, extension, width, height)
ITEMS = {
    "banner": (banner.html, "html", banner.W, banner.H),
    "host-on-nobus": (hosted.svg, "svg", hosted.W, hosted.H),
}


def build(out: Path = DIST, png: bool = False) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, (draw, ext, _w, _h) in ITEMS.items():
        path = out / f"{name}.{ext}"
        path.write_text(draw())
        written.append(path)
    if png:
        written += _png(out)
    return written


def _png(out: Path) -> list[Path]:
    from playwright.sync_api import sync_playwright  # optional: pip install pawabase-badges[png]

    done = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for name, (_draw, ext, w, h) in ITEMS.items():
            page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
            page.goto((out / f"{name}.{ext}").resolve().as_uri())
            target = out / f"{name}.png"
            page.screenshot(path=str(target), omit_background=(name == "host-on-nobus"))
            done.append(target)
        browser.close()
    return done
