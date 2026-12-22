# badges

Draws the banner and the "Hosted on Nobus" badge in the main README. Pure Python, no runtime dependencies; the output is
deterministic, so the files in `dist/` are always what this code produces.

```bash
cd badges
PYTHONPATH=src python -m pawabase_badges            # SVGs into dist/
PYTHONPATH=src python -m pawabase_badges --png      # and PNGs (pip install playwright && playwright install chromium)
pip install -e '.[dev]' && pytest                   # valid SVG, black and white only, Nobus logo embedded
```

Pawabase is black and white: the tests fail if any hue sneaks in.

- `src/pawabase_badges/theme.py` the palette and fonts
- `linefield.py` the line landscape behind the banner
- `banner.py` and `hosted.py` the two pieces
- `assets/` the Pawabase white logo, and Nobus's own logo (from nobus.io, used with credit as the host)
