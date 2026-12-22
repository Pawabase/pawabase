"""The Pawabase website's light theme (pawabase-website/src/components/dev/theme.ts): white page, near-black ink,
cool greys, one pale blue wash. No orange; the logo is the black lockup."""
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[2] / "assets"
DIST = Path(__file__).resolve().parents[2] / "dist"

PAGE = "#ffffff"
INK = "#1c1d1f"
KEY = "#202124"
SOFT = "#6f737a"
FAINT = "#9aa0a8"
LINE = "#e4e7ec"
DASH = "#dde1e6"
DOT = "#d9dde3"
CELL = "#eff1f4"
WASH_A = "#e9effd"
WASH_B = "#f4f6fb"
SUNK = "#fafafb"
BLUE = "#3b5bc8"
BLUE_BG = "#ebf0fd"

LOGO = "#111113"
PALETTE = {LOGO, SUNK, PAGE, INK, KEY, SOFT, FAINT, LINE, DASH, DOT, CELL, WASH_A, WASH_B, BLUE, BLUE_BG}

SANS = "Inter,-apple-system,system-ui,'Segoe UI',sans-serif"
MONO = "'JetBrains Mono',ui-monospace,SFMono-Regular,Menlo,monospace"
