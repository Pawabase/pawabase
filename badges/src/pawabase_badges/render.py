"""Writes the SVGs, and optionally PNGs, into dist/."""
from pathlib import Path

from . import banner, hosted
from .theme import DIST

ITEMS = {"banner": (banner.svg, banner.W, banner.H), "host-on-nobus": (hosted.svg, hosted.W, hosted.H)}


def build(out: Path = DIST, png: bool = False) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for name, (draw, _w, _h) in ITEMS.items():
        path = out / f"{name}.svg"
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
        for name, (_draw, w, h) in ITEMS.items():
            page = browser.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
            page.goto((out / f"{name}.svg").resolve().as_uri())
            target = out / f"{name}.png"
            page.screenshot(path=str(target), omit_background=False)
            done.append(target)
        browser.close()
    return done
