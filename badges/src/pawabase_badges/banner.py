"""The README banner, laid out like the website's hero: dotted ground, dashed rails with plus marks, a raised Studio panel."""
from .common import data_uri, font_face, ground, logo
from .theme import BORDER, CANVAS, INK, IVORY, MONO, MUTED, SANS, SOFT

W, H = 1600, 720
LEFT, RIGHT, TOP, BOTTOM = 96, 1504, 96, 640


def _plus(x: int, y: int) -> str:
    return f'<path d="M{x - 7} {y}H{x + 7}M{x} {y - 7}V{y + 7}" stroke="#fff" stroke-opacity=".45"/>'


def _rails() -> str:
    dash = 'stroke="#fff" stroke-opacity=".16" stroke-dasharray="4 6"'
    lines = (
        f'<line x1="{LEFT}" y1="0" x2="{LEFT}" y2="{H}" {dash}/><line x1="{RIGHT}" y1="0" x2="{RIGHT}" y2="{H}" {dash}/>'
        f'<line x1="0" y1="{TOP}" x2="{W}" y2="{TOP}" {dash}/><line x1="0" y1="{BOTTOM}" x2="{W}" y2="{BOTTOM}" {dash}/>'
    )
    return lines + "".join(_plus(x, y) for x in (LEFT, RIGHT) for y in (TOP, BOTTOM))


def svg() -> str:
    px, py, pw = 800, 196, RIGHT - 800 - 48  # the raised panel
    shot_w = 1000
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Pawabase: the backend you don't have to build">
<style>{font_face()}</style>
<defs>
<clipPath id="panel"><rect x="{px}" y="{py}" width="{pw}" height="{BOTTOM - py}" rx="16"/></clipPath>
<linearGradient id="fade" x1="0" y1="0" x2="0" y2="1"><stop offset=".68" stop-color="{CANVAS}" stop-opacity="0"/><stop offset="1" stop-color="{CANVAS}" stop-opacity="1"/></linearGradient>
</defs>
<rect width="{W}" height="{H}" fill="{CANVAS}"/>
{ground(W, H)}
{_rails()}
<text x="{RIGHT}" y="{TOP - 30}" text-anchor="end" fill="{MUTED}" font-family="{MONO}" font-size="13" letter-spacing="2.6">OPEN SOURCE  ·  MIT</text>
{logo(LEFT + 4, TOP + 50, 250)}
<text x="{LEFT}" y="{TOP + 218}" fill="{IVORY}" font-family="{SANS}" font-size="64" font-weight="600" letter-spacing="-2">The backend you</text>
<text x="{LEFT}" y="{TOP + 292}" fill="{IVORY}" font-family="{SANS}" font-size="64" font-weight="600" letter-spacing="-2">don't have to build.</text>
<text x="{LEFT}" y="{TOP + 350}" fill="{SOFT}" font-family="{SANS}" font-size="22">Accounts, data, files, realtime and automations,</text>
<text x="{LEFT}" y="{TOP + 384}" fill="{SOFT}" font-family="{SANS}" font-size="22">ready on day one. Yours to keep.</text>
<rect x="{LEFT}" y="{TOP + 424}" width="196" height="48" rx="24" fill="{IVORY}"/>
<text x="{LEFT + 98}" y="{TOP + 454}" text-anchor="middle" fill="{INK}" font-family="{SANS}" font-size="16" font-weight="600">Get started</text>
<rect x="{LEFT + 212}" y="{TOP + 424}" width="196" height="48" rx="24" fill="#fff" fill-opacity=".05" stroke="{BORDER}"/>
<text x="{LEFT + 310}" y="{TOP + 454}" text-anchor="middle" fill="{IVORY}" font-family="{SANS}" font-size="16" font-weight="600">Pawabase Cloud</text>
<rect x="{px}" y="{py}" width="{pw}" height="{BOTTOM - py}" rx="16" fill="#19191c"/>
<g clip-path="url(#panel)">
<image href="{data_uri('studio-overview.jpg', 'image/jpeg')}" x="{px}" y="{py}" width="{shot_w}"/>
<rect x="{px}" y="{py}" width="{pw}" height="{BOTTOM - py}" fill="url(#fade)"/>
</g>
<rect x="{px + .5}" y="{py + .5}" width="{pw - 1}" height="{BOTTOM - py - 1}" rx="16" fill="none" stroke="{BORDER}"/>
</svg>
"""
