# badges

Draws the banner and the Nobus badge in the main README. Pure Python, no runtime dependencies; the output is
deterministic, so the files in `dist/` are always what this code produces.

```bash
cd badges
PYTHONPATH=src python -m pawabase_badges            # SVGs into dist/
PYTHONPATH=src python -m pawabase_badges --png      # and PNGs (pip install playwright && playwright install chromium)
pip install -e '.[dev]' && pytest                   # valid SVG, website palette only, Nobus logo embedded
```

Both use the website's light theme; the tests fail if a colour outside its palette appears.

- `src/pawabase_badges/theme.py` the palette and fonts
- `banner.py` and `hosted.py` the two pieces
- `assets/` the Pawabase black logo, and Nobus's own logo (from nobus.io, used with credit as the host)
