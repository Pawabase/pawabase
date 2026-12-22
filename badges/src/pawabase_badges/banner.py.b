"""The README banner, laid out like the website's hero: dotted ground, a small chip, one big line, one quiet line, and a pale panel
holding a stack of sheets. No buttons."""
from .common import ground, logo
from .theme import BLUE, BLUE_BG, CELL, FAINT, INK, KEY, LINE, PAGE, SANS, SOFT, WASH_A, WASH_B

W, H = 1600, 760


def _sheet(x: float, y: float, w: float, h: float, lift: float, rows: int = 0) -> str:
    out = [f'<rect x="{x}" y="{y - lift}" width="{w}" height="{h}" rx="16" fill="{PAGE}" stroke="{LINE}"/>']
    for i in range(rows):
        ry = y - lift + 150 + i * 56
        out.append(f'<line x1="{x}" y1="{ry - 22}" x2="{x + w}" y2="{ry - 22}" stroke="{LINE}"/>')
        out.append(f'<rect x="{x + 36}" y="{ry - 4}" width="{[120, 150, 100, 140, 110][i % 5]}" height="10" rx="5" fill="{CELL}"/>')
        out.append(f'<rect x="{x + w * 0.42}" y="{ry - 4}" width="{[90, 70, 110, 80, 100][i % 5]}" height="10" rx="5" fill="{CELL}"/>')
        out.append(f'<rect x="{x + w - 36 - 76}" y="{ry - 9}" width="76" height="20" rx="10" fill="{BLUE_BG if i % 3 != 1 else CELL}"/>')
    return "".join(out)


def svg() -> str:
    px, py, pw, ph = 128, 470, W - 256, 400  # the pale panel, running off the bottom edge
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Pawabase: your whole backend, open source">
<defs>
<clipPath id="stage"><rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="28"/></clipPath>
<linearGradient id="wash" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{WASH_A}"/><stop offset="1" stop-color="{WASH_B}"/></linearGradient>
</defs>
<rect width="{W}" height="{H}" fill="{PAGE}"/>
{ground(W, H)}
{logo(W / 2 - 80, 56, 160)}
<rect x="{W / 2 - 128}" y="128" width="256" height="34" rx="17" fill="{PAGE}" stroke="{LINE}"/>
<rect x="{W / 2 - 118}" y="134" width="46" height="22" rx="11" fill="{BLUE_BG}"/>
<text x="{W / 2 - 95}" y="150" text-anchor="middle" fill="{BLUE}" font-family="{SANS}" font-size="12.5" font-weight="500">MIT</text>
<text x="{W / 2 - 62}" y="150" fill="{INK}" font-family="{SANS}" font-size="14" font-weight="500">Open source, yours to keep</text>
<text x="{W / 2}" y="252" text-anchor="middle" fill="{INK}" font-family="{SANS}" font-size="74" font-weight="500" letter-spacing="-3.4">Your whole backend, ready.</text>
<text x="{W / 2}" y="310" text-anchor="middle" fill="{SOFT}" font-family="{SANS}" font-size="24" font-weight="500">Data, APIs, sign-in, files and automations in one place,</text>
<text x="{W / 2}" y="344" text-anchor="middle" fill="{SOFT}" font-family="{SANS}" font-size="24" font-weight="500">built in Studio and shared with everyone who works on the app.</text>
<rect x="{px}" y="{py}" width="{pw}" height="{ph}" rx="28" fill="url(#wash)"/>
<g clip-path="url(#stage)">
{_sheet(px + 250, py + 118, pw - 500, 340, 46)}
{_sheet(px + 200, py + 118, pw - 400, 340, 24)}
{_sheet(px + 150, py + 118, pw - 300, 340, 0, rows=5)}
</g>
<rect x="{px + 190}" y="{py + 50}" width="150" height="14" rx="7" fill="{KEY}"/>
<rect x="{px + 190 + 170}" y="{py + 50}" width="90" height="14" rx="7" fill="{FAINT}" fill-opacity=".5"/>
</svg>
"""
