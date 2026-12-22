"""The one big "Host Pawabase on Nobus" badge, with Nobus's own logo. It links to Nobus from the README."""
from .common import data_uri, font_face, ground
from .theme import BORDER, CANVAS, IVORY, MONO, MUTED, SANS, SOFT

W, H = 1000, 240


def svg() -> str:
    logo_h = 84
    logo_w = round(logo_h * 1072 / 374)
    lx = W - 48 - logo_w
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Host Pawabase on Nobus">
<title>Host Pawabase on Nobus</title>
<style>{font_face()}</style>
<rect x=".5" y=".5" width="{W - 1}" height="{H - 1}" rx="20" fill="{CANVAS}" stroke="{BORDER}"/>
{ground(W, H)}
<text x="48" y="78" fill="{MUTED}" font-family="{MONO}" font-size="13" letter-spacing="3">DEPLOY IN LAGOS</text>
<text x="48" y="140" fill="{IVORY}" font-family="{SANS}" font-size="42" font-weight="600" letter-spacing="-1.4">Host Pawabase on Nobus</text>
<text x="48" y="184" fill="{SOFT}" font-family="{SANS}" font-size="20">Your own private backend, close to your users.</text>
<line x1="{lx - 40}" y1="48" x2="{lx - 40}" y2="{H - 48}" stroke="#fff" stroke-opacity=".16" stroke-dasharray="4 6"/>
<image href="{data_uri('nobus-logo.png', 'image/png')}" x="{lx}" y="{(H - logo_h) // 2}" width="{logo_w}" height="{logo_h}"/>
</svg>
"""
