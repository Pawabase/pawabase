"""The Pawabase website's palette and type (see pawabase-website/DESIGN.md): dark canvas, ivory ink, fine quiet borders.
Orange appears only inside the logo mark."""
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[2] / "assets"
DIST = Path(__file__).resolve().parents[2] / "dist"

CANVAS = "#111214"
PANEL = "#19191c"
IVORY = "#fcf8f5"
SOFT = "#a9a8a6"
MUTED = "#8b8b94"
BORDER = "#2e3035"
INK = "#1a1816"
ORANGE = "#ff6a00"  # the logo only

# every colour a drawing may use; tests check against this
PALETTE = {CANVAS, PANEL, IVORY, SOFT, MUTED, BORDER, INK, "#ffffff", ORANGE}

SANS = "'Plus Jakarta Sans',system-ui,sans-serif"
MONO = "'JetBrains Mono',ui-monospace,SFMono-Regular,Menlo,monospace"
